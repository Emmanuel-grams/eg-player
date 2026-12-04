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
from . import automix, enhance
from . import lyrics as lyr
from .db import Library, Row

OFF, ALL, ONE = "off", "all", "one"
LEVELS = ("off", "auto", "song", "album")
DITHERS = ("none", "tpdf", "shaped")
DITHER_NAMES = {"none": "none, plainly rounded", "tpdf": "TPDF", "shaped": "TPDF, shaped"}
CONVERTERS = ("quick", "good", "best", "finest")
CONVERTER_NAMES = {"quick": "FFmpeg's own converter", "good": "soxr, 20 bits", "best": "soxr, 28 bits", "finest": "soxr, 33 bits"}
MODES = ("stereo", "mono", "sides", "left", "right")
MODE_NAMES = {"stereo": "stereo", "mono": "mono (the middle alone)", "sides": "the sides alone", "left": "left alone, in both",
              "right": "right alone, in both"}
LOWEST = -50.0         # dB the volume goes down to, before silence
# karaoke: how much the voice in the middle is turned down (percent of it taken out between the crossovers), and where it begins
KARAOKE = (0, 50, 80, 100)
KARAOKE_NAMES = {0: "Off", 50: "Voice half as loud", 80: "Voice much quieter", 100: "Voice as low as it goes"}
KARAOKE_LO = (80, 100, 150)
KARAOKE_LO_NAMES = {80: "Low voices too (some bass goes)", 100: "Most voices", 150: "All the bass kept"}
REFERENCE = -18.0      # LUFS, ReplayGain 2: what a ReplayGain tag's gain brings a song to
# Even volume, as Spotify does it: a song (or its album, as it plays through) is brought to one of three levels by ITU-R BS.1770,
# measured on this PC or read from ReplayGain tags. Normal and Quiet lift a soft song only as far as its highest true peak stays
# 1 dB below full scale; Loud lifts it all the way and lets the peak guard (a look-ahead true-peak limiter) catch what goes over,
# as Spotify's Loud has a limiter. With the peak guard off, Loud keeps the 1 dB too.
TARGETS = {"loud": -11.0, "normal": -14.0, "quiet": -19.0}
TARGET_NAMES = {"loud": "Loud", "normal": "Normal", "quiet": "Quiet"}
CEILING = -1.0         # dBTP a soft song's peaks may be lifted to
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
        self.balance = "songs"  # shuffled by songs; by albums, each kept in order; by artists, each as often as any other
        self.repeat = OFF
        self._plain: list[Row] | None = None
        self.rnd = random.Random()
        self.serial = 0         # one more each time it's set anew: what goes on with it knows whether it's still this one

    def set(self, rows: list[Row], at: int = 0):
        """A new queue. at: where it starts; with shuffle on, -1 shuffles them all, the first of them first."""
        self.serial += 1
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
        """Shuffled, with songs of the same artist kept apart where that's possible; or whole albums shuffled, their songs in order;
        or artists taken in turns, so one with three songs comes as often as one with three hundred, until its songs run out."""
        if self.balance == "albums":
            groups: dict = {}
            for r in rows:
                groups.setdefault(automix.album_of(r) or os.path.dirname(r.path), []).append(r)
            order = list(groups.values())
            self.rnd.shuffle(order)
            rows[:] = [r for g in order for r in sorted(g, key=lambda r: (r.disc or 0, r.track or 0, r.path, r.sub))]
            return
        if self.balance == "artists":
            groups = {}
            for r in rows:
                groups.setdefault((r.artist or "").casefold(), []).append(r)
            for g in groups.values():
                self.rnd.shuffle(g)
            out, last = [], None
            live = list(groups.values())
            while live:
                self.rnd.shuffle(live)
                if last is not None and len(live) > 1 and live[0] is last:
                    live.append(live.pop(0))
                for g in live:
                    out.append(g.pop())
                last = live[-1]
                live = [g for g in live if g]
                if last not in live:
                    last = None
            rows[:] = out
            return
        self.rnd.shuffle(rows)
        for i in range(1, len(rows)):
            if rows[i].artist == rows[i - 1].artist:
                for k in range(i + 1, min(i + 12, len(rows))):
                    if rows[k].artist != rows[i - 1].artist:
                        rows[i], rows[k] = rows[k], rows[i]
                        break

    def mixed(self, rows: list[Row]) -> list[Row]:
        """These, in the order the shuffle as it's set would put them"""
        rows = list(rows)
        self._mix(rows)
        return rows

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
    lyricsNoted = Signal()           # lyrics_note: what listening for the song's words is doing
    waveChanged = Signal()
    settingsChanged = Signal(str)
    failed = Signal(str)             # something to tell
    waiting = Signal(object)         # a song that begins once it can be read (a CD's track being read)
    ratingChanged = Signal()
    started = Signal()               # sound begins: anything else that plays should stop
    _lyrics_ready = Signal(int, object)

    def __init__(self, library: Library, qs, eq: equalizer.Equalizer | None = None, parent=None):
        super().__init__(parent)
        self.lib, self.qs, self.eq = library, qs, eq
        self.engine: eng.Engine | None = None
        self.leave_compare = None           # set while versions are compared
        self.broken = ""                # why there's no engine
        self.queue = Queue()
        self.go_on = None               # what the queue goes on with when it ends: () -> [Row]
        self.source = ""                # what the queue was made of, in words
        self.playing = self.paused = False
        self.pos = self._shown = 0.0
        self.stop_after = False
        self.fade = 1.0                  # the sleep timer's, and the alarm's: 0 … 1, times the volume
        self.lyrics = lyr.Lyrics()
        self.lyrics_note = ""
        self.state = eng.State()
        self._serial = 1
        self._map: dict[int, Row] = {}
        self._id = self._next_id = 0
        self._next_at = -1
        self._changes = self._errors = self._ended = 0
        self._counted = False
        self._heard = 0.0
        self._play, self._play_secs = 0, 0.0    # the diary's row for the song playing, once it counts, and its seconds so far
        self._bad_in_row = 0
        self._token = 0
        self._resume_at = 0.0
        self._muted = False
        g = lambda k, d, t: qs.value("music/" + k, d, type=t)
        self.volume = max(0.0, min(1.0, g("volume", 1.0, float)))
        self.level = g("level", "auto", str) if g("level", "auto", str) in LEVELS else "auto"
        self.target = g("target", "normal", str) if g("target", "normal", str) in TARGETS else "normal"
        self.preamp = max(-12.0, min(12.0, g("preamp", 0.0, float)))
        self.output = g("output", "", str)
        self.exclusive = bool(g("exclusive", False, bool))
        self.balance = max(-1.0, min(1.0, g("balance", 0.0, float)))
        self.mono = g("mono", 0, int) if g("mono", 0, int) in (0, 1, 2) else 0
        self.crossfeed = max(0.0, min(1.0, g("crossfeed", 0.0, float)))
        self.crossfade = max(0.0, min(12.0, g("crossfade", 0.0, float)))
        # AutoMix: one song into the next on the beat, where what was worked out allows it (automix.py)
        self.automix = bool(g("automix", False, bool))
        self.automix_beats = g("automix_beats", 16, int) if g("automix_beats", 16, int) in automix.LENGTHS else 16
        self.automix_stretch = g("automix_stretch", 6, int) if g("automix_stretch", 6, int) in automix.STRETCHES else 6
        self.mix_plan: automix.Plan | None = None   # for the change to the next song, if there's one
        self.want_traits = None                      # asks for songs to be worked out at once (rows)
        # karaoke: the voice in the middle turned down by this much (percent), between karaoke_lo Hz and 8 kHz
        self.karaoke = g("karaoke", 0, int) if g("karaoke", 0, int) in KARAOKE else 0
        self.karaoke_lo = g("karaoke_lo", 100, int) if g("karaoke_lo", 100, int) in KARAOKE_LO else 100
        self.lyrics_tr = bool(g("lyrics_tr", True, bool))     # the translation line shown, where there's one
        # the sound's path (P4)
        self.guard = bool(g("guard", True, bool))
        self.dither = g("dither", "tpdf", str) if g("dither", "tpdf", str) in DITHERS else "tpdf"
        self.converter = g("converter", "best", str) if g("converter", "best", str) in CONVERTERS else "best"
        self.follow = bool(g("follow", True, bool))
        self.asio_left = max(0, min(63, g("asio_left", 0, int)))
        self.asio_right = max(0, min(63, g("asio_right", 1, int)))
        self.asio_buffer = max(0, min(32768, g("asio_buffer", 0, int)))
        self.drivers: dict[str, eng.Driver] = {}     # what ASIO drivers said of themselves, once asked
        self.driver_errors: dict[str, str] = {}      # or why they couldn't
        # the monitor section: for listening now, so not kept, but for how much dim takes and the calibration
        self.dim_db = max(-40.0, min(-3.0, g("dim_db", -20.0, float)))
        try:
            self.cal_db = float(g("cal_db", "", str)) if g("cal_db", "", str) else None
        except ValueError:
            self.cal_db = None
        self.cal_spl = max(40.0, min(120.0, g("cal_spl", 83.0, float)))
        self.monitor = {"mode": "stereo", "swap": False, "flip_left": False, "flip_right": False}
        self.dimmed = False
        self.noise = 0
        self.speed = 1.0
        self.pitch = 0
        self.fx = enhance.Enhancements(qs, lambda: self.engine, self)
        self.remaster_for = None      # (path, sub) -> Remaster's processors for that song by strength: set by the music page
        self.ready_for = None         # a song -> whether it can be read yet (no: a CD's track still being read), or None: always
        self.heard_elsewhere = None   # a song not in the library (a server's) heard enough to count: told here, not counted
        self._waiting = None          # (at, start, paused) of the song that waits for that
        self._held = -1               # the next song, not given to the engine yet for that reason
        self.stems_for = None         # a song -> (its stems' file, how they're mixed) when it plays from them, or None: the same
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
        self.queue.balance = str(g("shuffle_by", "songs", str)) if str(g("shuffle_by", "songs", str)) in ("songs", "albums", "artists") else "songs"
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
            self._apply_path()
            self._apply_output()
            self.engine.volume(self._vol())
            self._apply_shape()
            self._apply_karaoke()
            self._apply_monitor()
            self._apply_eq()
            self._apply_filter()
            self._ir = {}
            self.fx.apply()
            self.load_impulses()
            s = self.engine.poll()
            self._changes, self._errors, self._ended = s.changes, s.errors, s.ended
        return self.engine is not None

    def configure(self, other: eng.Engine, eq: bool = True, fx: bool = True, aids: bool = False, song=None):
        """Another engine set up to sound as this one does (for exporting): its equalizer, enhancements, and if asked the listening aids
        (balance, mono, crossfeed). Speed and the volume aren't part of it. `song` (with .path, .sub and .begin): Remaster as for that
        one, and its stems if it plays from them."""
        keep = self.engine
        self.engine = other
        try:
            other.eq([], 0.0)
            if eq:
                self._apply_eq()
            other.shape(self.balance, self.mono, self.crossfeed, 0.0) if aids else other.shape(0.0, 0, 0.0, 0.0)
            rack = []
            if fx:
                own = song is not None and self.remaster_for is not None
                rack = self.fx.rack_with(self.remaster_for(song.path, getattr(song, "sub", 0))) if own else self.fx.rack()
            other.fx(rack, self.fx.match and not self.fx.leveled() if fx else False)
            if fx and song is not None:
                self._stems(song, other)
        finally:
            self.engine = keep

    def shutdown(self):
        try:
            self._note_heard()
        except Exception:
            pass
        self.save()
        self._timer.stop()
        power.keep_awake("music")
        if self.engine is not None:
            self.engine.close()
            self.engine = None
        eng.asio_release()

    def _vol(self) -> float:
        v = 0.0 if self._muted else self.volume if self.volume in (0.0, 1.0) else 10 ** (LOWEST * (1 - self.volume) ** 1.2 / 20)
        v *= max(0.0, min(1.0, self.fade))
        return v * 10 ** (self.dim_db / 20) if self.dimmed and v else v

    def set_fade(self, g: float):
        """Turned down by the sleep timer as it ends, or up by the alarm as it begins (0 … 1); not saved"""
        g = max(0.0, min(1.0, float(g)))
        if abs(g - self.fade) < 1e-4:
            return
        self.fade = g
        if self.engine is not None:
            self.engine.volume(self._vol())

    def gain(self, row: Row, at: int = -1) -> float:
        """How a song is turned down or up, linear: to the level chosen (TARGETS), by itself or as part of its album."""
        if self.level == "off":
            return 1.0
        lufs, peak = self.loudness(row, self._by_album(row, at))
        if lufs is None:
            return 1.0
        g = TARGETS.get(self.target, -14.0) + self.preamp - lufs
        if g > 0 and peak is not None and not (self.target == "loud" and self.guard):
            g = max(0.0, min(g, CEILING - peak))
        return 10 ** (max(-24.0, min(15.0, g)) / 20)

    def _by_album(self, row: Row, at: int) -> bool:
        """Whether a song is levelled as part of its album: always (album), never (song), or as it plays through its album (auto)"""
        if self.level != "auto":
            return self.level == "album"
        items, own = self.queue.items, automix.album_of(row)
        if not own or not 0 <= at < len(items) or self.queue.shuffle:
            return False
        return any(0 <= k < len(items) and automix.album_of(items[k]) == own and items[k] is not row for k in (at - 1, at + 1))

    def loudness(self, row: Row, album: bool = False) -> tuple[float | None, float | None]:
        """(LUFS, highest true peak in dBTP) of a song, or of its album: from ReplayGain tags, or as measured on this PC. An album
        measured on this PC counts once each of its songs is; until then, the song alone."""
        if album:
            if row.album_gain is not None:
                return REFERENCE - row.album_gain, 20 * math.log10(row.album_peak) if row.album_peak and row.album_peak > 0 else None
            got = self._album_loudness(row)
            if got is not None:
                return got
        if row.gain is not None:
            return REFERENCE - row.gain, 20 * math.log10(row.peak) if row.peak and row.peak > 0 else row.true_peak
        if row.lufs is not None:
            return row.lufs, row.true_peak
        return None, None

    def _album_loudness(self, row: Row) -> tuple[float, float | None] | None:
        """An album's loudness from its songs' as measured: their energy, weighed by how long they are"""
        own = automix.album_of(row)
        if not own:
            return None
        col = "own_album" if getattr(row, "own_album", None) == own else "album_id"
        try:
            got = self.lib.db.execute(f"SELECT duration, lufs, true_peak FROM songs WHERE {col} = ? AND sound = 0", (own,)).fetchall()
        except Exception:
            return None
        if not got or any(l is None for _, l, _ in got):
            return None
        total = sum(max(0.1, d or 0) for d, _, _ in got)
        e = sum(max(0.1, d or 0) * 10 ** (l / 10) for d, l, _ in got) / total
        peaks = [p for _, _, p in got if p is not None]
        return 10 * math.log10(max(e, 1e-12)), (max(peaks) if peaks else None)

    def level_words(self, row: Row, at: int = -1) -> str:
        """What even volume does to a song, in words: +2.5 dB, the album to Normal (-14 LUFS), held back by its peaks"""
        album = self._by_album(row, at)
        lufs, _peak = self.loudness(row, album)
        if lufs is None:
            return "not measured yet"
        t = TARGETS.get(self.target, -14.0)
        g = 20 * math.log10(self.gain(row, at))
        want = t + self.preamp - lufs
        words = f"{g:+.1f} dB, {'the album' if album else 'the song'} to {TARGET_NAMES.get(self.target, 'Normal')} ({t:.0f} LUFS)".replace("-", "−")
        if want > 0 and g < min(15.0, want) - .05:
            words += ", lifted only as far as its peaks allow"
        return words

    def _regain(self):
        """The level of the song playing and the next, anew"""
        now = self.now()
        if now is not None and self.engine is not None:
            self.engine.gain(self._id, self.gain(now, self.queue.at))
        self._plan_next()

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

    def _apply_karaoke(self):
        if self.engine is not None:
            self.engine.karaoke(self.karaoke / 100, self.karaoke_lo, 8000.0)

    @property
    def asio(self) -> str:
        """The ASIO driver music plays through, or ""."""
        return self.output[5:] if self.output.startswith("asio:") else ""

    def _apply_output(self):
        if self.engine is None:
            return
        if self.asio:
            self.engine.asio(self.asio_left, self.asio_right, self.asio_buffer)
            self.engine.output(eng.ASIO, self.asio)
        else:
            self.engine.output(eng.EXCLUSIVE if self.exclusive else eng.SHARED, self.output)

    def _apply_path(self):
        if self.engine is not None:
            self.engine.path(self.guard, DITHERS.index(self.dither), CONVERTERS.index(self.converter), self.follow)

    def _apply_monitor(self):
        if self.engine is not None:
            m = self.monitor
            self.engine.monitor(MODES.index(m["mode"]), m["swap"], m["flip_left"], m["flip_right"])

    def driver(self, name: str = "", ask: bool = True) -> eng.Driver | None:
        """What an ASIO driver (the one in use if no name) says of itself. Asking loads it, unless it's playing: done once, then
        kept, unless `ask` is "again"."""
        name = name or self.asio
        if not name:
            return None
        if ask == "again" or ask and name not in self.drivers and name not in self.driver_errors:
            d = eng.asio_info(name)
            if d is not None:
                self.drivers[name] = d
                self.driver_errors.pop(name, None)
            else:
                self.drivers.pop(name, None)
                self.driver_errors[name] = eng.asio_error
        return self.drivers.get(name)

    # ------------------------------------------------------------------ the monitor section
    def level_db(self) -> float | None:
        """The volume in dB, as the device gets it (without dimming or silence); None: all the way down."""
        v = self.volume
        return None if v <= 0 else 0.0 if v >= 1 else LOWEST * (1 - v) ** 1.2

    def set_level_db(self, db: float):
        db = max(LOWEST + 0.1, min(0.0, db))
        self.set_volume(1.0 if db >= 0 else 1 - (-db / -LOWEST) ** (1 / 1.2))

    def spl(self) -> float | None:
        """How loud -20 dBFS pink noise is where you sit now, in dB SPL, once calibrated."""
        db = self.level_db()
        if self.cal_db is None or db is None or self._muted:
            return None
        return self.cal_spl + db - self.cal_db + (self.dim_db if self.dimmed else 0.0)

    def calibrate(self, spl: float | None = None):
        """This volume is the reference: -20 dBFS pink noise measures `spl` dB SPL (or as before)."""
        if spl is not None:
            self.cal_spl = max(40.0, min(120.0, float(spl)))
            self.qs.setValue("music/cal_spl", self.cal_spl)
        db = self.level_db()
        if db is not None:
            self.cal_db = db
            self.qs.setValue("music/cal_db", f"{db:.3f}")
        self.settingsChanged.emit("calibration")

    def forget_calibration(self):
        self.cal_db = None
        self.qs.setValue("music/cal_db", "")
        self.settingsChanged.emit("calibration")

    def to_reference(self):
        if self.cal_db is not None:
            self.set_dim(False)
            self.set_level_db(self.cal_db)

    def set_dim(self, on: bool):
        self.dimmed = bool(on)
        if self.engine is not None:
            self.engine.volume(self._vol())
        self.settingsChanged.emit("dim")

    def set_monitor(self, **kw):
        """mode (stereo, mono, sides, left, right), swap, flip_left, flip_right"""
        for k, v in kw.items():
            if k in self.monitor and (k != "mode" or v in MODES):
                self.monitor[k] = v if k == "mode" else bool(v)
        if self._need():
            self._apply_monitor()
        self.settingsChanged.emit("monitor")

    def monitor_on(self) -> bool:
        m = self.monitor
        return m["mode"] != "stereo" or m["swap"] or m["flip_left"] or m["flip_right"]

    def monitor_text(self) -> str:
        m = self.monitor
        parts = [MODE_NAMES[m["mode"]]] if m["mode"] != "stereo" else []
        if m["swap"]:
            parts.append("left and right exchanged")
        flips = [w for w, on in (("left", m["flip_left"]), ("right", m["flip_right"])) if on]
        if flips:
            parts.append(" and ".join(flips) + " turned over")
        return ", ".join(parts)

    def set_noise(self, which: int):
        """Pink noise to calibrate with: 0 off, 1 left, 2 right, 3 both. Music pauses for it."""
        which = which & 3
        if which and self.playing and not self.paused:
            self.set_paused(True)
        self.noise = which
        if self._need():
            self.engine.noise(which)
        self.settingsChanged.emit("noise")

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
                self._apply_output()
                self._apply_eq()
            elif key in ("guard", "dither", "converter", "follow"):
                self._apply_path()
                if key == "guard" and self.level != "off" and self.target == "loud":
                    self._regain()
            elif key in ("asio_left", "asio_right", "asio_buffer"):
                self.engine.asio(self.asio_left, self.asio_right, self.asio_buffer)
            elif key == "dim_db" and self.dimmed:
                self.engine.volume(self._vol())
            elif key in ("balance", "mono", "crossfeed", "crossfade"):
                self._apply_shape()
            elif key in ("automix", "automix_beats", "automix_stretch"):
                self._plan_next()
            elif key in ("karaoke", "karaoke_lo"):
                self._apply_karaoke()
            elif key in ("level", "preamp", "target"):
                self._regain()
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

    def set_balance(self, kind: str):
        """Shuffle by songs, albums or artists"""
        kind = kind if kind in ("songs", "albums", "artists") else "songs"
        self.queue.balance = kind
        self.qs.setValue("music/shuffle_by", kind)
        if self.queue.shuffle:  # what's to come, shuffled anew that way
            self.queue.set_shuffle(False)
            self.queue.set_shuffle(True)
            self._plan_next()
            self.queueChanged.emit()
        self.settingsChanged.emit("shuffle_by")

    def set_repeat(self, kind: str):
        self.queue.repeat = kind
        self.qs.setValue("music/repeat", kind)
        self._plan_next()
        self.settingsChanged.emit("repeat")

    def let_go(self, paths) -> dict | None:
        """The tag editor is about to write these files: the engine lets go of the ones it has open. Says what to go on with
        (take_back), or None if it had none of them."""
        if self.engine is None or not self.playing:
            return None
        norm = {os.path.normcase(p) for p in paths}
        now = self.now()
        cur = now is not None and os.path.normcase(now.path) in norm
        nxt = 0 <= self._next_at < len(self.queue.items) and self._next_id and os.path.normcase(self.queue.items[self._next_at].path) in norm
        if not cur and not nxt:
            return None
        held = ([now.path] if cur else []) + ([self.queue.items[self._next_at].path] if nxt else [])
        state = {"cur": cur, "row": now, "pos": self.pos, "paused": self.paused, "heard": self._heard, "held": held}
        if cur:
            self._timer.stop()
            self.engine.stop()
        else:
            self._next_id = 0
            self.engine.next(None)
        return state

    def take_back(self, state: dict | None, moved: dict[str, str] | None = None):
        """Goes on where it was after let_go, with the file's new name if it has one."""
        if not state or self.engine is None:
            return
        if state["cur"]:
            row = state["row"]
            if self.now() is not row or not self.playing:     # something else was played meanwhile
                return
            new = (moved or {}).get(row.path)
            if new and not os.path.exists(row.path) and os.path.exists(new):
                row.path = new
            self._id = self._new_id(row)
            self._stems(row)
            self.engine.play(row.path, max(0.0, state["pos"]), row.begin or 0.0, row.finish or 0.0, self.gain(row, self.queue.at), self._id,
                             self.paused)
            self._changes = self.engine.poll().changes
            self.pos, self._heard = state["pos"], state["heard"]
            self._timer.start()
        self._plan_next()

    def renew(self, moved: dict[str, str]):
        """Songs changed by the tag editor: the queue's own follow, with their new name and tags. moved: old path → new path."""
        if not moved:
            return
        now = self.now()
        hit = False
        for row in {id(r): r for r in self.queue.items + (self.queue._plain or [])}.values():
            new = moved.get(row.path)
            if new is None:
                continue
            fresh = self.lib.by_path(new, row.sub)
            if fresh is None:
                row.path = new
            else:
                for name in Row.__slots__:
                    setattr(row, name, getattr(fresh, name))
            hit = hit or row is now
        self.queueChanged.emit()
        if hit:
            self.songChanged.emit()
            self.stateChanged.emit()

    # ------------------------------------------------------------------ playing
    def now(self) -> Row | None:
        return self.queue.now()

    @property
    def duration(self) -> float:
        r = self.now()
        return r.duration or 0.0 if r is not None else 0.0

    def choose(self, rows: list[Row], at: int = -1, chosen=None) -> tuple[list[Row], int]:
        """What of these is played or queued: songs that never play by themselves stay out, and so do second copies of one song,
        except the one chosen. chosen: True, the song at `at` was chosen (a double-click); None, only when it's the only one;
        "all", every song was (files opened). Says (the songs, where `at` is among them now, -1 for none)."""
        if chosen == "all" or not rows:
            return list(rows), at
        keep = rows[at] if 0 <= at < len(rows) and (chosen is True or len(rows) == 1) else None
        lib = self.lib
        out = [r for r in rows if r is keep or not lib.is_held(r)]
        out = lib.one_each_rows(out, keep)
        if at < 0:
            return out, -1
        if keep is not None:
            return out, next((i for i, r in enumerate(out) if r is keep), 0)
        left = {id(r) for r in out}
        later = next((r for r in rows[at:] if id(r) in left), None)
        return out, next((i for i, r in enumerate(out) if r is later), 0)

    def play(self, rows: list[Row], at: int = 0, source: str = "", chosen=None, start: float = 0.0):
        """chosen: see choose(). start: seconds into the song at `at` (an audiobook goes on where it was left)"""
        if not rows:
            return
        rows, at = self.choose(rows, at, chosen)
        if not rows:
            self.failed.emit("These songs play only when you choose one of them yourself.")
            return
        self.queue.set(rows, at)
        self.source = source
        self._bad_in_row = 0
        self.queueChanged.emit()
        self._begin(self.queue.at, start)

    def _begin(self, at: int, start: float = 0.0, paused: bool = False):
        row = self.queue.items[at] if 0 <= at < len(self.queue.items) else None
        if row is None or not self._need():
            return
        if self.ready_for is not None and not self.ready_for(row):   # it begins when it can be read
            self._waiting = (at, start, paused)
            self.waiting.emit(row)
            return
        self._waiting = None
        if self.leave_compare is not None:      # versions were being compared: that's over now
            self.leave_compare()
        self._note_heard()
        self.queue.at = at
        self._id = self._new_id(row)
        self._stems(row)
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
        last = self.queue.repeat == ALL and self.queue.at == len(self.queue.items) - 1   # a big shuffle goes on before it repeats
        if (at < 0 or last) and not self.stop_after and self.go_on is not None and self.queue.items:  # the last one: more to come?
            try:
                more = self.go_on()
                more = self.choose(more)[0] if more else []
            except Exception:
                more = []
            if more:
                self.queue.insert(more, False)
                self.queueChanged.emit()
                at = self.queue.following()
        row = self.queue.items[at] if at >= 0 else None
        self._next_at = at
        self.mix_plan = None
        self._held = -1
        if row is not None and self.ready_for is not None and not self.ready_for(row):   # given when it can be read
            self._held, row = at, None
        if row is None:
            self._next_id = 0
            self.engine.next(None)
        else:
            self._next_id = self._new_id(row)
            self.mix_plan = self._mix(self.now(), row)
            self._stems(row)
            self.engine.next(row.path, row.begin or 0.0, row.finish or 0.0, self.gain(row, at), self._next_id, mix=self.mix_plan, after=self._id)

    def readable(self):
        """A song that waited to be read can be now: it begins, and what follows is planned again"""
        w, self._waiting = self._waiting, None
        if w is not None:
            self._begin(*w)
        elif self.playing and self._held >= 0:
            self._plan_next()

    def _stems(self, row, engine=None):
        """Just before a song goes to the engine: whether it plays from its stems, and how they're mixed"""
        e = engine if engine is not None else self.engine
        if e is None or row is None or self.stems_for is None:
            return
        got = self.stems_for(row)
        e.stems(row.path, getattr(row, "begin", 0.0) or 0.0, *(got or ("", "")))

    def _mix(self, a: Row | None, b: Row) -> automix.Plan | None:
        """AutoMix's plan for the change from a to b, or None for the usual change: it's off, b follows a on its album, or what was
        worked out doesn't allow it (if a song isn't worked out yet, it's asked for, and the change planned again when it is)"""
        if not self.automix or a is None or b is None or a is b or automix.runs_on(a, b):
            return None
        try:
            ta, tb = self.lib.traits(a.path, a.sub or 0), self.lib.traits(b.path, b.sub or 0)
        except Exception:
            return None
        if ta is None or tb is None:
            if self.want_traits is not None:  # not worked out yet (not one that was tried and couldn't be)
                self.want_traits([r for r, t in ((a, ta), (b, tb)) if t is None and not self.lib.worked_out(r.path, r.sub or 0)])
            return None
        p = automix.plan(ta, tb, self.automix_beats, self.automix_stretch / 100)
        if p is not None and self.pos > p.ramp_from - 0.5:  # too late for this one: where it would have begun has gone by
            return None
        return p

    def _changed(self):
        """Another song: everything about it."""
        self._counted = False
        self._heard = 0.0
        self._play, self._play_secs = 0, 0.0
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

    def reload_lyrics(self):
        """The song's lyrics looked for again (a draft made or taken away)"""
        row, token = self.now(), self._token
        if row is None:
            return
        try:
            got = lyr.find(row.path, row.sub, row.title)
        except Exception:
            got = lyr.Lyrics()
        self._on_lyrics(token, got)

    def note_lyrics(self, text: str):
        if text != self.lyrics_note:
            self.lyrics_note = text
            self.lyricsNoted.emit()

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
    def add(self, rows: list[Row], soon: bool = False, chosen=None):
        """One song queued is chosen; of several, those that never play by themselves stay out (see choose())"""
        if not rows:
            return
        if len(rows) > 1 and chosen != "all":
            many = len(rows)
            rows, _ = self.choose(rows, -1, chosen)
            if not rows:
                self.failed.emit(f"These {many} songs play only when you choose one of them yourself.")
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
        if r is None or not self.playing:
            return
        if (r.id or 0) < 0:      # not in the library: an audiobook's part (books.py keeps its place), or a server's song (it's told)
            d = r.duration or 0
            if not self._counted and self.heard_elsewhere is not None and (self._heard >= 240 or d and self._heard >= d * COUNTS):
                self._counted = True
                try:
                    self.heard_elsewhere(r)
                except Exception:
                    pass
            return
        if self._counted:   # the diary: how long it was listened to, in the end
            if self._play and self._heard > self._play_secs + 1:
                try:
                    self.lib.heard(self._play, self._heard)
                except Exception:
                    pass
                self._play_secs = self._heard
            return
        d = r.duration or 0
        if self._heard >= 240 or d and self._heard >= d * COUNTS:
            self._counted = True
            try:
                self._play, self._play_secs = self.lib.played(r, self._heard), self._heard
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
        elif "sound device" in text or "exclusive mode" in text or "ASIO" in text or "outputs chosen" in text or "kind of sample" in text:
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
                self._stems(r)
                self.engine.next(r.path, r.begin or 0.0, r.finish or 0.0, self.gain(r, later), self._next_id)

    def _at_end(self):
        self._note_heard()
        stopped = self.stop_after
        if stopped:
            self.stop_after = False
            self.settingsChanged.emit("stop_after")
            if self.queue.at + 1 < len(self.queue.items):
                self.queue.at += 1
        elif self._held >= 0:            # what follows wasn't readable in time: it begins when it is
            at, self._held = self._held, -1
            self._begin(at)
            return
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
            out.append(("Level", self.level_words(r, self.queue.at), "changed" if g != 1 else "idle"))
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
            out.append(("Volume", "muted" if self._muted or not self.volume else f"{20 * math.log10(self._vol()):.1f} dB" + (" (dimmed)" if self.dimmed else ""), "changed"))
        changed = any(k == "changed" for _, _, k in out)
        if not self.guard:
            over = f": {s.overs} samples went beyond full scale in this song" if s.overs else ", nothing went beyond full scale in this song"
            out.append(("Peak guard", "off" + over, "less" if s.overs else "idle"))
        else:       # on every song, also one left as it is
            out.append(("Peak guard", self.guard_text(s), "changed" if s.guard_events or s.guard < 0.999 else "idle"))
        if self.monitor_on():
            out.append(("Monitor", self.monitor_text(), "changed"))
        if self.noise:
            out.append(("Calibration", "pink noise from the " + ("left" if self.noise == 1 else "right" if self.noise == 2 else "both"), "changed"))
        rate = r.rate or 0
        if s.out_rate and rate and s.out_rate != rate:
            out.append(("Converted", f"{rate / 1000:g} to {s.out_rate / 1000:g} kHz, with {CONVERTER_NAMES[self.converter]}", "changed"))
        if s.out_rate and 0 < s.out_bits < 32 and not s.neutral and (changed or self.monitor_on()):
            out.append(("Dither", f"{DITHER_NAMES[self.dither]}, to {s.out_bits} bits", "changed" if self.dither != "none" else "less"))
        if s.out_rate:
            own = s.kind in (eng.EXCLUSIVE, eng.ASIO)
            how = "exclusive" if s.kind == eng.EXCLUSIVE else "ASIO" if s.kind == eng.ASIO else "through Windows' mixer" if s.kind == eng.SHARED else ""
            bits = eng.ASIO_TYPES.get(s.asio_type, f"{s.out_bits}-bit") if s.kind == eng.ASIO else f"{s.out_bits}-bit"
            out.append(("Output", f"{s.device}, {how}, {bits}, {s.out_rate / 1000:g} kHz, {self.delay_text(s)}".replace(", ,", ","),
                        "same" if own and s.out_bits >= min(24, r.bits or 24) else "less"))
        else:
            out.append(("Output", f"ASIO, {self.asio}" if self.asio else "exclusive" if self.exclusive else "through Windows' mixer", "idle"))
        return out

    @staticmethod
    def guard_text(s) -> str:
        """What the peak guard did in this song."""
        if s.guard_events:
            n = s.guard_events
            secs = s.guard_frames / max(1, s.out_rate or 48000)
            return (f"came in {'once' if n == 1 else f'{n} times'} in this song, at most {20 * math.log10(max(1e-6, s.guard_most)):.1f} dB, "
                    f"for {secs:.1f} s in all")
        return f"{20 * math.log10(max(1e-3, s.guard)):.1f} dB just now" if s.guard < 0.999 else "on, not needed in this song"

    @staticmethod
    def delay_text(s) -> str:
        """How far behind the device is: its own figure (ASIO's driver), its buffer, or what Windows' mixer holds."""
        if not s.out_rate:
            return ""
        frames = s.latency + eng.LOOK + max(0, s.fx_lat)
        return f"{frames / s.out_rate * 1000:.1f} ms behind ({frames} frames)"

    def signal_word(self) -> tuple[str, str]:
        """In a few words, and which of the four it is."""
        r = self.now()
        if r is None:
            return "", "idle"
        path = self.signal_path()
        if any(k == "changed" for a, _, k in path if a not in ("Output",)):
            if any(k == "changed" for a, _, k in path if a not in ("Converted", "Peak guard", "Output")):
                return f"{r.format}, changed by you", "changed"
            if any(k == "changed" for a, _, k in path if a == "Converted"):
                return f"{r.format}, converted", "changed"
            return f"{r.format}, peaks guarded", "changed"
        if not r.lossless:
            return r.format, "less"
        return (f"{r.format}, untouched", "same") if path[-1][2] == "same" else (f"{r.format}, Windows' mixer", "less")
