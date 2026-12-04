"""The Music tab: the library's folders and scans, what the looks ask for, now playing, the queue, playlists, the small window."""
from __future__ import annotations

import json
import os
import random
import sqlite3
import subprocess
import threading
import time

from PySide6.QtCore import QPoint, QRect, QSettings, QSize, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QDesktopServices, QFont, QPainter
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QMenu,
                               QMessageBox, QPlainTextEdit, QPushButton, QStackedWidget, QVBoxLayout, QWidget)

from .. import access, media, motion, paths, slidepanel, theme
from ..corner import FULL, WINDOW, CornerButton
from . import db, engine, radio, scan, shuffles, tags
from . import analysis, automix, enhance, remaster, stems
from .analysis import Analyzer
from .covers import Covers
from .looks import Browse, LibraryLook, MiniQueue, StageLook, StudioLook
from .player import KARAOKE_LO_NAMES, KARAOKE_NAMES, LEVELS, TARGET_NAMES, TARGETS, MusicPlayer
from .ui import CoverView, Elided, Seek, button, clock, count, font, long_time

LOOKS = ("Library", "Studio", "Stage")
RESCAN_AFTER = 600
FULL_EVERY = 12 * 3600    # seconds between automatic scans of the whole PC; in between, only folders with music are checked
SCAN_SEEN = 900           # ms: a scan that's over by then isn't mentioned
FILTER_HELP = """\
Words search everywhere:
    harbour nora

Filters, joined with “and”, “or”, “not” and brackets:
    format is lossless and rating at least 3
    year 1990..1999 or genre is jazz
    artist is "Nora Vale" and not played
    added within 30 days
    last before 6 months
    (genre is folk or genre is pop) and length under 4
    hires   lossless   favourite   unplayed   rated   lyrics

What can be asked for:
    title, artist, album, composer, genre, folder, key, format
    year, rating, plays, bpm, rate (kHz), bits, bitrate, loudness,
    length (minutes), track, disc, channels, added, last

How:
    is   has   at least   at most   over   under   from..to   within
"""


class MusicPage(QWidget):
    miniRequested = Signal()
    fullRequested = Signal()
    saverRequested = Signal()
    equalizerRequested = Signal()
    immersive = Signal(bool)          # the stage takes the whole window
    lookChanged = Signal(int)
    told = Signal(str)                # for the status bar
    stateChanged = Signal()           # title, media controls
    scanChanged = Signal()            # what a scan is doing
    discoverChanged = Signal()        # songs were worked out, or working them out was started or stopped
    remasterChanged = Signal()        # what Remaster does with the song playing
    stemsChanged = Signal()           # how the song playing stands with its stems (split, being split...)
    traitsFound = Signal(str, int)    # a song's tempo, key and likeness were worked out
    playlistsChanged = Signal()       # one was made, renamed or deleted (the taskbar's list shows them)
    _scanned = Signal(int, object)
    _opened = Signal(int, object, bool)
    _cd_read = Signal(int, str)       # a CD's track read into the cache (its number, its file)
    _cd_failed = Signal(int, str)
    _server_got = Signal(str)         # a server's song fetched into the cache (its file)
    _server_failed = Signal(str, str)

    def __init__(self, qs: QSettings, eq, hide_after=lambda: 2.0, parent=None):
        super().__init__(parent)
        self.qs, self._hide_after = qs, hide_after
        data = paths.data_dir()
        tags.WORKS_FROM_TITLES = self.qs.value("music/titles_on", True, type=bool)
        self.lib = db.Library(str(data / "music.db"), *self.rules())
        self.lib.copies = self.copies_rules()
        self.covers = Covers(str(data / "music-covers"), self)
        self.player = MusicPlayer(self.lib, qs, eq, self)
        self.browse = Browse(qs, self.lib)
        self.analyzer = Analyzer(self)
        # the library worked out while the PC is idle (or all of it now, when asked)
        self.discover_on = qs.value("music/discover_on", True, type=bool)
        self.discover_idle = int(qs.value("music/discover_idle", analysis.IDLE_MINUTES, type=int))
        self.discover_battery = qs.value("music/discover_battery", True, type=bool)
        self.discover_now = False
        self.analyzer.more = lambda: self.lib.unanalysed(20) if not self._closing_lib else []
        self.analyzer.allowed = self._may_discover
        self.player.go_on = self._go_on
        self.player.want_traits = lambda rows: [self.analyzer.want(r) for r in rows]
        self._closing_lib = False
        # Remaster: the song playing and the next looked at now, the library's while the PC is idle (as songs are worked out)
        self.remaster_rules = remaster.read_rules(str(qs.value("music/remaster_rules", "") or ""))
        self.remaster_scan = remaster.Scanner(self)
        self.remaster_scan.more = lambda: self.lib.unremastered(20) if self.remaster_wanted() and not self._closing_lib else []
        self.remaster_scan.allowed = self._may_discover
        self.remaster_scan.ready.connect(self._on_remastered)
        self.player.remaster_for = self.remaster_for
        # Stems: the song playing and the next split as the Stems enhancements want them, and played from their stems
        self.stems_rules = stems.read_rules(str(qs.value("music/stems_rules", "") or ""))
        self.splitter = stems.Splitter(self.stems_rules, self)
        self.splitter.ready.connect(self._on_split)
        self.splitter.progress.connect(self._on_split_progress)
        self._split_shown = -1
        self._stems_timer = QTimer(self, singleShot=True, interval=150, timeout=self._stems_song)   # a knob turned: once
        self.player.fx.applied = self._stems_timer.start
        self.player.stems_for = self.stems_for
        self._discover_timer = QTimer(self, interval=15000, timeout=self.analyzer.poke)
        self._discover_timer.timeout.connect(self.remaster_scan.poke)
        self._discover_timer.start()
        self._space: radio.Space | None = None   # the songs worked out, as points, for song radio; made again when it's wanted
        self._space_old = True
        self._waiting_radio = None          # radio asked for songs not worked out yet: (ids, what to do)
        self.go_on_on = qs.value("music/go_on", False, type=bool)
        self._radio_queue = False           # the queue is a radio: it goes on by itself
        self._pool: list[int] = []          # a big shuffle's songs not in the queue yet: more of them as it comes to its end
        self._pool_serial = -1              # ...while it's that queue
        how = str(qs.value("music/surprise", "week"))
        self.surprise_how = how if how in dict(shuffles.SURPRISE) else "week"
        self.wave = b""
        self.scanning = False
        self.scan_text = ""
        self.scan_seen = False
        self._asked = False               # the scan was asked for: what it found is said
        self._again: tuple = ()
        self._proc: subprocess.Popen | None = None
        self._token = self._open_token = 0
        self._last_scan = 0.0
        self._started = False
        self._stage_bad = False
        self.look = int(qs.value("music/look", 0, type=int))
        if self.look not in (0, 1, 2):
            self.look = 0
        self._now_fixed = int(qs.value("music/now", -1, type=int))
        self.in_now = False
        self.full = False                 # it fills the screen
        self.immersed = False             # the stage has the whole window
        self.views: dict[str, QWidget] = {}
        self.stack = motion.pages(QStackedWidget(), 10)
        o = QVBoxLayout(self)
        o.setContentsMargins(0, 0, 0, 0)
        o.addWidget(self.stack)
        self.qpanel: QueuePanel | None = None
        self.fxpanel = None
        self.scope_window = None           # the analyzer's window, once it's wanted
        self.compare_window = None
        self.deliver_window = None
        self.lyrics_work = None           # lyrics by listening (lyricswork.py), once asked for
        self.diary_window = None
        self.processors_window = None
        self.monitor_window = None
        self.tags_window = None
        self.cd_window = None
        self.convert_window = None
        self.cd_cache = None              # the CD playing, its tracks read into files (cd.Cache)
        self.books_window = None
        self.tap_window = None
        self.alarms = None                # the alarm clock (alarm.py): the main window's, given here
        self.alarm_window = None
        self.alarm_card = None
        self.visuals_window = None        # Bars, Wave, Rings, Stereo and MilkDrop (visuals_window.py)
        self.carry_window = None          # copying to a phone or USB (carry_window.py)
        self.server_window = None         # music on your own server (server_window.py)
        self.server_cache = None          # its songs fetched to play (servers.Cache), once one plays
        self.zipper = None                # folders exported as zips (folder_zip.py), once one is
        self.zip_strip = None
        self.mini: MiniMusic | None = None
        self._toast = QLabel("", self)
        self._toast.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._toast.setStyleSheet("background: rgba(12,12,16,235); color: #ffffff; border-radius: 6px; padding: 9px 16px;")
        self._toast.hide()
        self._toast_timer = QTimer(self, singleShot=True, interval=3600, timeout=self._toast.hide)
        self.setAcceptDrops(True)
        pl = self.player
        pl.songChanged.connect(self._on_song)
        pl.stateChanged.connect(self.stateChanged)
        pl.failed.connect(self.tell)
        pl.waiting.connect(self._on_waiting)
        pl.ready_for = self._readable
        self._cd_read.connect(self._on_cd_read)
        self._cd_failed.connect(lambda n, why: self.tell(f"Track {n} of the CD can't be read: {why}"))
        self._server_got.connect(lambda path: self.player.readable())
        self._server_failed.connect(self._on_server_failed)
        pl.heard_elsewhere = self._heard_on_server
        self.analyzer.ready.connect(self._on_wave)
        self.analyzer.progress.connect(self._on_discovered)
        self.covers.colorFound.connect(self._on_color)
        self._scanned.connect(self._on_scan)
        self._opened.connect(self._on_opened)
        self._changes = QTimer(self, singleShot=True, interval=900, timeout=lambda: self._refresh("library"))
        self._rules_soon = QTimer(self, singleShot=True, interval=900, timeout=self._use_rules)
        self._seen_timer = QTimer(self, singleShot=True, interval=SCAN_SEEN, timeout=self._scan_takes_long)
        from .book_player import BookPlayer
        from ..comfort import SleepTimer
        self.books = BookPlayer(self)
        from . import books as bk
        r = bk.read_rules(str(qs.value("music/book_rules", "") or ""))
        if r != self.lib.book_rules:     # chosen in Settings while the library was shut: the first scan sees to it
            try:
                self.lib.set_book_rules(r)
            except sqlite3.Error:
                pass
        self.sleep = SleepTimer(self)
        self.sleep.fading.connect(pl.set_fade)
        self.sleep.done.connect(self._on_sleep_done)
        self._rise = QTimer(self, interval=250, timeout=self._rising)     # an alarm's sound rising
        self._rise_from = self._rise_for = 0.0
        pl.restore()
        QTimer.singleShot(2500, self._recover_tags)

    def hide_after(self) -> float:
        return self._hide_after()

    def show_analyzer(self):
        if self.scope_window is None:
            from .analyzer import Analyzer as Window
            self.scope_window = Window(self)
        a = self.scope_window
        if a.isMinimized():
            a.showNormal()
        a.show()
        a.raise_()
        a.activateWindow()

    def show_compare(self, files: list[str] | None = None):
        if self.compare_window is None:
            from .compare import CompareWindow
            self.compare_window = CompareWindow(self)
        c = self.compare_window
        if c.isMinimized():
            c.showNormal()
        c.show()
        c.raise_()
        c.activateWindow()
        if files:
            c.open(files)

    def show_deliver(self, files: list[str] | None = None, check: bool = False):
        """Export as heard (or check files, if `check`)."""
        if self.deliver_window is None:
            from .deliver_window import DeliverWindow
            self.deliver_window = DeliverWindow(self)
        d = self.deliver_window
        if d.isMinimized():
            d.showNormal()
        d.show()
        d.raise_()
        d.activateWindow()
        d.tabs.setCurrentIndex(1 if check else 0)
        if files:
            d.add(files, check)

    # ------------------------------------------------------------------ audio CDs, converting
    def show_cd(self):
        if self.cd_window is None:
            from .cd_window import CdWindow
            self.cd_window = CdWindow(self)
        else:
            self.cd_window.fill_drives()
        self._front(self.cd_window)

    def show_convert(self, rows=None, split: bool = False, files: list[str] | None = None):
        """Songs into another format (split: a CUE sheet's songs, each into a file of its own)"""
        if self.convert_window is None:
            from .convert_window import ConvertWindow
            self.convert_window = ConvertWindow(self)
        w = self.convert_window
        if rows:
            w.add_rows(rows, split)
        if files:
            w.add_files(files)
        self._front(w)

    def show_carry(self, rows=None):
        """Songs onto a phone, a USB drive or a memory card: `rows` chosen, if given"""
        if self.carry_window is None:
            from .carry_window import CarryWindow
            self.carry_window = CarryWindow(self)
        else:
            self.carry_window._fill_lists()
        if rows:
            self.carry_window.add_rows(rows)
        self._front(self.carry_window)

    # ------------------------------------------------------------------ your own server
    def show_servers(self):
        if self.server_window is None:
            from .server_window import ServerWindow
            self.server_window = ServerWindow(self)
        self._front(self.server_window)

    def _servers_cache(self):
        if self.server_cache is None:
            from . import servers as sv
            self.server_cache = sv.Cache(str(paths.cache_dir() / "server"), self.server_cache_bytes(),
                                         ready=lambda p: self._emit_cd(self._server_got, p),
                                         failed=lambda p, why: self._emit_cd(self._server_failed, p, why))
        return self.server_cache

    def server_cache_bytes(self) -> int:
        """How much of the servers' songs is kept on this PC (Settings): off keeps only what plays now and next"""
        on = self.qs.value("servers/keep_on", True, type=bool)
        return int(self.qs.value("servers/keep_gb", 2, type=int)) * 10 ** 9 if on else 0

    def servers_changed(self):
        """Settings: how much is kept"""
        if self.server_cache is not None:
            self.server_cache.most = self.server_cache_bytes()

    def server_rows(self, server, items) -> list:
        """Rows for a server's songs: not in the library (id -1), each a file in the cache that's fetched before it plays"""
        c = self._servers_cache()
        rows = []
        for it in items:
            s = tags.Song(path=c.path(server, it), title=it.title, artist=it.artist, album=it.album, albumartist=it.albumartist,
                          track=it.track, disc=it.disc, duration=it.duration, year=it.year, codec=(it.suffix or "").upper())
            if it.genre:
                s.genres = [g.strip() for g in it.genre.split(";") if g.strip()]
            r = self._row(s)
            r.id = -1
            rows.append(r)
        return rows

    def play_server(self, server, items, at: int = 0, source: str = "", shuffle: bool = False, add: str = ""):
        """A server's songs: played from at (or shuffled), or added to the queue (add "next" or "end")"""
        rows = self.server_rows(server, items)
        if not rows:
            return
        if add:
            self.player.add(rows, add == "next", chosen="all")
            self.tell(f"{count(len(rows), 'song')} added to the queue")
            return
        if shuffle:
            random.shuffle(rows)
            at = 0
        self._radio_queue = False
        self._pool = []
        self.player.play(rows, at, source or server.name or "Your server", "all")

    def _on_server_failed(self, path: str, why: str):
        c = self.server_cache
        got = c.items.get(os.path.normcase(path)) if c is not None else None
        title = got[1].title if got else ""
        self.tell(f"“{title}” couldn't be fetched from the server: {why}" if title else f"A song couldn't be fetched from the server: {why}")

    def _heard_on_server(self, row):
        """A server's song heard enough to count: the server is told (it keeps its own plays), nothing is kept here"""
        c = self.server_cache
        got = c.items.get(os.path.normcase(row.path)) if c is not None and row.path else None
        if got is None or not self.qs.value("servers/tell_played", True, type=bool):
            return
        server, item = got

        def work():
            try:
                server.played(item)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def show_books(self):
        if self.books_window is None:
            from .books_window import BooksWindow
            self.books_window = BooksWindow(self)
        else:
            self.books_window.refresh()
        self._front(self.books_window)

    def show_tap(self, row=None):
        """Timing a song's lyrics by tapping: the one playing, or `row`"""
        row = row or self.player.now()
        if row is None:
            self.tell("Play a song first.")
            return
        if self.tap_window is None:
            from .tap_window import TapWindow
            self.tap_window = TapWindow(self, row)
        elif (self.tap_window.row.path, self.tap_window.row.sub) != (row.path, row.sub):
            w = self.tap_window
            if w.tapper.changed and len(w.tapper) and QMessageBox.question(
                    w, "Time the lyrics", f"Keep the times tapped for “{w.row.title or os.path.basename(w.row.path)}” first?") == QMessageBox.Yes:
                w.keep()
            w.load(row)
        self._front(self.tap_window)

    def mark_books(self, folders, book: bool | None):
        """Folders' files as audiobooks (True), as music (False), or as the rules say (None): they move on a quick scan, now"""
        n = 0
        try:
            for f in dict.fromkeys(os.path.normpath(x) for x in folders if x):
                n += self.lib.set_book_mark(f, book)
        except sqlite3.Error as e:
            self.tell(f"That couldn't be kept: {e}")
            return
        self.tell("They go to Audiobooks after a quick look for music." if book else
                  "They go back among the songs after a quick look for music." if book is False else "As the rules say, after a quick look for music.")
        if n:
            self.rescan(light=True, asked=False)

    def set_book_rules(self, rules: dict):
        try:
            n = self.lib.set_book_rules(rules)
        except sqlite3.Error:
            return
        if n:
            self.rescan(light=True, asked=False)

    # ------------------------------------------------------------------ the sleep timer (the music's: the films have their own)
    def set_sleep(self, minutes: int):
        """minutes; -1: the end of this song (or chapter); 0: off"""
        if minutes == -1:
            self.sleep.set(0)
            self.player.set_stop_after(True)
            self.tell("Stops after this one")
            return
        if self.player.stop_after and minutes >= 0:
            self.player.set_stop_after(False)
        self.sleep.set(max(0, int(minutes)))
        self.player.set_fade(1.0)
        if minutes > 0:
            self.tell(f"Sleep timer: {minutes} minutes")

    def sleep_words(self) -> str:
        if self.player.stop_after:
            return "Stops after this one"
        left = self.sleep.left
        return f"Stops in {int(left // 60) + 1} min" if self.sleep.mode > 0 else ""

    # ------------------------------------------------------------------ visuals
    def show_visuals(self):
        if self.visuals_window is None:
            from .visuals_window import VisualsWindow
            self.visuals_window = VisualsWindow(self)
        self._front(self.visuals_window)

    def visuals_changed(self):
        """The visuals' settings changed (Settings, Music)"""
        if self.visuals_window is not None:
            self.visuals_window.apply_settings()

    # ------------------------------------------------------------------ the alarm clock
    def show_alarms(self):
        if self.alarms is None:
            return
        if self.alarm_window is None:
            from .alarm_window import AlarmWindow
            self.alarm_window = AlarmWindow(self, self.alarms)
        self._front(self.alarm_window)

    def ring(self, a):
        """An alarm rings: its music, rising from silence; a card with Snooze and Stop"""
        from . import alarm as al
        pl = self.player
        self.sleep.set(0)
        if pl.stop_after:
            pl.set_stop_after(False)
        if a.volume:
            pl.set_volume(a.volume / 100)
        if pl.muted:
            pl.set_muted(False)
        pl.set_fade(0.0 if a.fade else 1.0)
        if not self._alarm_music(a):
            s = tags.Song(path=al.chime_file(str(paths.cache_dir())), title="Alarm", duration=120.0, codec="pcm_s16le", rate=22050,
                          bits=16, channels=1)
            self.player.play([self._row(s)], 0, "Alarm", "all")
        self._rise_from, self._rise_for = time.monotonic(), a.fade * 60.0
        if a.fade:
            self._rise.start()
        if self.alarm_card is not None:
            self.alarm_card.close()
        from .alarm_window import AlarmCard
        self.alarm_card = AlarmCard(self, a, self.alarms.snooze_minutes() if self.alarms else al.SNOOZE, self._snooze, self._stop_alarm)
        self.alarm_card.destroyed.connect(lambda *_: setattr(self, "alarm_card", None))
        self.alarm_card.show()
        self.alarm_card.raise_()
        self.alarm_card.activateWindow()
        self.tell(f"Alarm{': ' + a.label if a.label else ''}")

    def _alarm_music(self, a) -> bool:
        """The alarm's music, playing; False if there's none"""
        pl = self.player
        if a.plays == "queue" and pl.queue.items:
            if pl.now() is None:
                pl.play_at(0)
            elif not pl.playing:
                pl.toggle()
            else:
                pl.set_paused(False)
            return pl.playing
        if a.plays == "book":
            b = next((x for x in self.lib.book_list() if not x.done and x.place), None)
            if b is not None:
                self.books.play(b)
                return pl.playing
        if a.plays == "playlist" and a.playlist:
            rows = self._playlist_rows(a.playlist)
            if rows:
                rows = list(rows)
                random.shuffle(rows)
                self.play(rows, 0, next((n for i, n, _ in self.lib.playlists() if i == a.playlist), "Alarm"), "all")
                return pl.playing
        ids = self.lib.ids("s.fav > 0 AND " + db.MUSIC) if a.plays == "liked" else []
        if not ids:
            ids = shuffles.every_song(self.lib)
        return bool(ids) and self.shuffle_from(ids, "Alarm") > 0 and pl.playing

    def _rising(self):
        f = (time.monotonic() - self._rise_from) / self._rise_for if self._rise_for > 0 else 1.0
        self.player.set_fade(min(1.0, f) ** 2)       # slow at first: the ear hears loudness so
        if f >= 1.0:
            self._rise.stop()

    def _snooze(self, a):
        self._rise.stop()
        self.player.set_paused(True)
        self.player.set_fade(1.0)
        if self.alarms is not None:
            self.alarms.snooze(a)
            self.tell(f"Snoozing: it rings again in {self.alarms.snooze_minutes()} minutes")

    def _stop_alarm(self):
        self._rise.stop()
        self.player.set_paused(True)
        self.player.set_fade(1.0)

    def _on_sleep_done(self):
        self.player.set_paused(True)
        self.player.set_fade(1.0)
        self.books.save()
        self.tell("Sleep timer: paused")

    @staticmethod
    def _front(w):
        if w.isMinimized():
            w.showNormal()
        w.show()
        w.raise_()
        w.activateWindow()

    def converted(self, files: list[str]):
        """New files made here: in the library at once if they're where it looks"""
        roots = [os.path.normcase(os.path.abspath(f)) for f in self.folders()]
        if self.whole_pc() or any(os.path.normcase(os.path.abspath(x)).startswith(r.rstrip("\\") + os.sep) for x in files for r in roots):
            self.rescan(light=True, asked=False)

    def play_cd(self, letter: str, toc, names: list[dict], at: int = 0, offset: int = 0):
        """The CD in a drive, from track at: each track is read into a file first (a few seconds), the next while it plays"""
        from . import cd
        if self.cd_cache is None or self.cd_cache.toc.key() != toc.key() or self.cd_cache.offset != offset:
            self.stop_cd()
            self.cd_cache = cd.Cache(cd.Drive(letter), toc, str(paths.cache_dir() / "cd"), offset,
                                     ready=lambda n, p: self._emit_cd(self._cd_read, n, p),
                                     failed=lambda n, why: self._emit_cd(self._cd_failed, n, why))
        c = self.cd_cache
        rows = []
        for t, f in zip(toc.audio, names):
            s = tags.Song(path=c.path(t.number), title=f.get("title", ""), artist=f.get("artist", ""), album=f.get("album", ""),
                          albumartist=f.get("albumartist", ""), track=t.number, tracks=len(toc.audio), duration=toc.seconds(t),
                          codec="CD", rate=cd.RATE, bits=16, channels=2)
            rows.append(self._row(s))
        at = max(0, min(at, len(rows) - 1))
        c.want(toc.audio[at].number)
        self.player.play(rows, at, f"CD: {names[0].get('album') or 'Audio CD'}" if names else "Audio CD", "all")

    @staticmethod
    def _emit_cd(sig, *a):
        try:
            sig.emit(*a)
        except RuntimeError:
            pass

    def stop_cd(self):
        """The drive let go of (copying needs it, or the disc goes)"""
        c, self.cd_cache = self.cd_cache, None
        if c is not None:
            c.stop()
            try:
                c.drive.close()
            except Exception:
                pass

    def _readable(self, row) -> bool:
        sc = self.server_cache
        if sc is not None and row.path and sc.has(row.path):     # a server's song: it plays once it's fetched
            if os.path.exists(row.path):
                try:
                    os.utime(row.path)          # the cache keeps what was played last
                except OSError:
                    pass
                return True
            sc.want(row.path)
            return False
        c = self.cd_cache
        if c is None or not row.path or not os.path.normcase(row.path).startswith(os.path.normcase(c.folder)):
            return True
        if os.path.exists(row.path):
            return True
        n = int(row.track or 0)
        if n:
            c.want(n)
        return False

    def _on_waiting(self, row):
        sc = self.server_cache
        if sc is not None and row.path and sc.has(row.path):
            self.tell(f"Fetching “{row.title or 'the song'}” from the server…")
            return
        self.tell(f"Reading track {row.track or ''} from the CD…")

    def _on_cd_read(self, n: int, path: str):
        self.player.readable()

    # ------------------------------------------------------------------ lyrics by listening
    def _work(self):
        if self.lyrics_work is None:
            from .lyricswork import LyricsWork
            w = self.lyrics_work = LyricsWork(self)
            w.progress.connect(self._lyrics_progress)
            w.done.connect(self._lyrics_done)
            w.finished.connect(self._lyrics_finished)
        return self.lyrics_work

    def listen_lyrics(self, rows: list, mode: str = "auto"):
        """Lyrics by listening for these songs: written where there are none, timed where they aren't (mode "auto"), or as asked:
        "write", "time", "translate" (the translation line alone)"""
        from .. import captions
        rows = [r for r in rows if r is not None]
        if not rows:
            return
        if not captions.available():
            self.tell("The speech engine isn't part of this copy of Lyrelight.")
            return
        from ..captions_dialog import CaptionsDialog
        what = f"“{rows[0].title or os.path.basename(rows[0].path)}”" if len(rows) == 1 else f"{len(rows)} songs"
        dlg = CaptionsDialog(self.qs, "", self.window(), what + (" translate" if mode == "translate" else ""))
        if dlg.exec() != QDialog.Accepted:
            return
        from .lyricswork import job_for
        model = str(self.qs.value("captions/model", captions.default_model()))
        language = dlg.lang.currentData() or "auto"
        translate = mode == "translate" or dlg.chk_translate.isChecked()
        self._work().add([job_for(r, mode, model, language, translate, again=mode != "auto") for r in rows])
        from .. import power
        power.keep_awake("lyrics", system=True)
        now = self.player.now()
        if now is not None and any(r.path == now.path and (r.sub or 0) == (now.sub or 0) for r in rows):
            self.player.note_lyrics("Listening for the words…")
        self.tell("Listening for the words, on this PC" + (f": {len(rows)} songs, one after another" if len(rows) > 1 else "") + ".")

    def _is_now(self, job) -> bool:
        now = self.player.now()
        return now is not None and now.path == job.path and (now.sub or 0) == job.sub

    def _lyrics_progress(self, job, f: float):
        if self._is_now(job):
            self.player.note_lyrics(f"Listening for the words…  {f:.0%}")

    def _lyrics_done(self, job, text: str, made: bool):
        if self._is_now(job):
            self.player.note_lyrics("")
            self.player.reload_lyrics()
        w = self.lyrics_work
        if text != "skip" and (w is None or not w.waiting() and self._lyrics_alone):
            self.tell(text)
        self._lyrics_alone = w is not None and not w.waiting()

    _lyrics_alone = True

    def _lyrics_finished(self, made: int, failed: int):
        from .. import power
        power.keep_awake("lyrics")
        self.player.note_lyrics("")
        if made + failed > 1:
            self.tell(f"Lyrics by listening: {count(made, 'song')} done" + (f", {failed} not" if failed else "") + ".")
        self._lyrics_alone = True

    def lyrics_menu(self, at: QPoint):
        """What the lyrics view's right button offers"""
        from .. import captions
        pl, row, ly = self.player, self.player.now(), self.player.lyrics
        m = QMenu(self)
        if row is None:
            a = m.addAction("Nothing is playing")
            a.setEnabled(False)
        else:
            w = self.lyrics_work
            if w is not None and w.busy(row.path, row.sub or 0):
                m.addAction("Stop listening", w.stop)
            elif captions.available():
                if not ly:
                    m.addAction("Write the lyrics by listening…", lambda: self.listen_lyrics([row], "write"))
                elif not ly.timed:
                    m.addAction("Time these lyrics by listening…", lambda: self.listen_lyrics([row], "time"))
                elif ly.draft and ly.draft != "tapped":
                    m.addAction("Listen again…", lambda: self.listen_lyrics([row], ly.draft == "timed" and "time" or "write"))
                if ly.timed and ly.language != "en":
                    m.addAction("A translation line, in English…", lambda: self.listen_lyrics([row], "translate"))
            m.addAction("Time the lyrics by tapping…" if ly else "Write and time the lyrics…", lambda: self.show_tap(row))
            if ly.translated:
                a = m.addAction("Show the translation line")
                a.setCheckable(True)
                a.setChecked(pl.lyrics_tr)
                a.triggered.connect(lambda on: pl.set("lyrics_tr", on))
            if ly.draft:
                m.addSeparator()
                m.addAction("Save beside the song as .lrc…", lambda: self.save_lyrics(row))
                m.addAction("Remove the draft", lambda: self.remove_lyrics(row, "lines"))
            if ly.translated:
                m.addAction("Remove the translation line", lambda: self.remove_lyrics(row, "translation"))
            m.addSeparator()
            k = m.addMenu("Karaoke")
            g = QActionGroup(k)
            for v, t in KARAOKE_NAMES.items():
                a = k.addAction(t)
                a.setCheckable(True)
                a.setChecked(pl.karaoke == v)
                a.setActionGroup(g)
                a.triggered.connect(lambda _=False, v=v: pl.set("karaoke", v))
        m.popup(at)
        return m

    def save_lyrics(self, row):
        """The draft as an .lrc file beside the song: then it's the song's own (and other players find it)"""
        from . import lyrics as lyr
        d = lyr.load_draft(row.path, row.sub or 0)
        ly = lyr.draft_lyrics(d)
        if not ly:
            return
        if row.sub:
            name = "".join("_" if c in '\\/:*?"<>|' else c for c in (row.title or "song"))
            dest = os.path.join(os.path.dirname(row.path), name + ".lrc")
        else:
            dest = os.path.splitext(row.path)[0] + ".lrc"
        if os.path.exists(dest) and QMessageBox.question(self.window(), "Save the lyrics", f"“{os.path.basename(dest)}” is already "
                                                         f"there. Put these lyrics in its place?") != QMessageBox.Yes:
            return
        try:
            with open(dest, "w", encoding="utf-8") as f:
                f.write(lyr.to_lrc(ly))
        except OSError as e:
            QMessageBox.warning(self.window(), "Save the lyrics", f"They couldn't be saved there: {e.strerror or e}.")
            return
        lyr.remove_draft(row.path, row.sub or 0, "lines")
        self.player.reload_lyrics()
        self.tell(f"Saved as {os.path.basename(dest)}, beside the song.")

    def remove_lyrics(self, row, what: str):
        from . import lyrics as lyr
        lyr.remove_draft(row.path, row.sub or 0, what)
        self.player.reload_lyrics()

    def show_processors(self, key: str = ""):
        """The engineer's view of the enhancements; `key`: the one to show."""
        if self.processors_window is None:
            from .processors import ProcessorsWindow
            self.processors_window = ProcessorsWindow(self)
        w = self.processors_window
        if w.isMinimized():
            w.showNormal()
        w.show()
        w.raise_()
        w.activateWindow()
        if key:
            w.choose(key)

    def show_diary(self):
        """The listening diary: a day, a week, a month or a year of what was listened to, kept on this PC only."""
        if self.diary_window is None:
            from .diary_window import DiaryWindow
            self.diary_window = DiaryWindow(self)
        w = self.diary_window
        if w.isMinimized():
            w.showNormal()
        w.show()
        w.raise_()
        w.activateWindow()

    def show_monitor(self):
        """The monitor section: the level in dB, calibrated; dim; mono, the sides, one side alone; what the sound's path did."""
        if self.monitor_window is None:
            from .monitor import MonitorWindow
            self.monitor_window = MonitorWindow(self)
        w = self.monitor_window
        if w.isMinimized():
            w.showNormal()
        w.show()
        w.raise_()
        w.activateWindow()

    def show_tags(self, files: list[str] | None = None):
        """The tag editor, with these files; with none, the songs chosen in the list, if any."""
        if files is None:
            table = getattr(self.views.get(f"look{self.look}"), "table", None)
            picked = table.picked() if table is not None and hasattr(table, "picked") and table.isVisible() else []
            files = [r.path for r in picked if not r.sub]
        if self.tags_window is None:
            from .tagedit import TagEditor
            self.tags_window = TagEditor(self)
        w = self.tags_window
        if w.isMinimized():
            w.showNormal()
        w.show()
        w.raise_()
        w.activateWindow()
        if files:
            w.open(list(dict.fromkeys(files)))

    def files_changed(self, moved: dict[str, str], read: dict):
        """The tag editor changed these files (old path: new path), and read them again (new path: Song): the library and the queue
        follow at once."""
        try:
            for old, new in moved.items():
                if old != new:
                    self.lib.moved(old, new)
            self.lib.retag(read, self.covers.folder)
        except sqlite3.Error:
            QTimer.singleShot(500, lambda: self.rescan(asked=False))  # busy: the scan does it
        self.player.renew(moved)
        self._refresh("library")

    def _recover_tags(self):
        """A tag change stopped by a crash or a power cut is sorted out: each file is whole, old or new, with nothing left beside it."""
        file = str(paths.data_dir() / "tag-history.db")
        if not os.path.exists(file):
            return

        def work():
            from . import tagwrite
            try:
                h = tagwrite.History(file)
                try:
                    h.recover()
                finally:
                    h.close()
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def shutdown(self):
        if self.tags_window is not None:
            self.tags_window.quitting = True
            self.tags_window.close()
        if self.monitor_window is not None:
            self.monitor_window.quitting = True
            self.monitor_window.close()
        if self.processors_window is not None:
            self.processors_window.quitting = True
            self.processors_window.close()
        if self.deliver_window is not None:
            self.deliver_window.quitting = True
            self.deliver_window.close()
        if self.compare_window is not None:
            self.compare_window.quitting = True
            self.compare_window.close()
        if self.scope_window is not None:
            self.scope_window.quitting = True
            self.scope_window.close()
        if self.diary_window is not None:
            self.diary_window.quitting = True
            self.diary_window.close()
        self._rise.stop()
        for w in (self.cd_window, self.convert_window, self.books_window, self.tap_window, self.alarm_window, self.alarm_card,
                  self.visuals_window, self.carry_window, self.server_window):
            if w is not None:
                w.quitting = True
                w.close()
        self.stop_cd()
        if self.zipper is not None:       # a zip being made stops, and its part is taken away
            self.zipper.shutdown()
        if self.server_cache is not None:
            self.server_cache.stop()
        self.books.save()
        self.sleep.set(0)
        if self.lyrics_work is not None:
            self.lyrics_work.shutdown()
        self._stop_scan()
        self._seen_timer.stop()
        self._toast_timer.stop()
        self._changes.stop()
        if self.mini is not None:
            self.mini.hide()
        self.player.shutdown()
        self._discover_timer.stop()
        self._closing_lib = True
        self.analyzer.shutdown()
        self.remaster_scan.shutdown()
        self.splitter.shutdown()
        self.covers.shutdown()
        for v in self.views.values():
            s = getattr(v, "scene", None)
            if s is not None:
                s.shutdown()
            d = getattr(v, "details", None)
            if d is not None:
                d.inspector.shutdown()
            f = getattr(v, "flow", None)
            if f is not None:
                f.shutdown()
        self.lib.close()

    # ------------------------------------------------------------------ the looks
    def _make(self, name: str) -> QWidget:
        v = self.views.get(name)
        if v is None:
            from . import now
            v = {"look0": LibraryLook, "look1": StudioLook, "look2": StageLook, "now0": now.NowLibrary, "now1": now.NowStudio, "now2": now.NowStage}[name](self)
            self.views[name] = v
            self._say_full(v)
            self.stack.addWidget(v)
            access.make_keyboard(v)
        return v

    def set_full(self, on: bool):
        """Whether it fills the screen: what the buttons for it look like."""
        self.full = on
        for v in self.views.values():
            self._say_full(v)

    def _say_full(self, v):
        for part in (v, getattr(v, "bar", None), getattr(v, "controls", None)):
            b = getattr(part, "full", None)
            if isinstance(b, CornerButton):
                b.set(WINDOW if self.full else FULL)
            elif b is not None:
                theme.set_button_icon(b, "unfullscreen" if self.full else "fullscreen")
                b.setToolTip("Back to the window (F11, F)" if self.full else "Full screen (F11, F)")
                b.setAccessibleName("Exit full screen" if self.full else "Full screen")

    def begin(self):
        """The tab is shown for the first time."""
        if not self._started:
            self._started = True
            self._show_look()
            if time.monotonic() - self._last_scan > RESCAN_AFTER or not self._last_scan:
                QTimer.singleShot(250, self.look_again)

    def _show_look(self):
        kind = self.look
        if self.in_now:
            if self._now_fixed in (0, 1, 2):
                kind = self._now_fixed
        if kind == 2 and self._stage_bad:
            kind = 0
        v = self._make(("now" if self.in_now else "look") + str(kind))
        self.stack.setCurrentWidget(v)
        self.immersed = self.in_now and kind == 2
        self.immersive.emit(self.immersed)
        for p in (self.qpanel, self.fxpanel):
            if p is not None and p.is_open:
                p.raise_()
        self.lookChanged.emit(self.look)
        self._focus(v)

    def _focus(self, v):
        w = {LibraryLook: lambda: v.grid if v.stack.currentWidget() is v.grid else v.table, StudioLook: lambda: v.table, StageLook: lambda: v.flow if v.flow.open else v.map}.get(type(v))
        (w() if w else v).setFocus(Qt.OtherFocusReason)

    def set_look(self, i: int):
        if i == 2 and self._stage_bad:
            self.tell("The Stage can't be drawn on this PC's graphics.")
            self.lookChanged.emit(self.look)
            return
        if i in (0, 1, 2):
            if self.in_now and self._now_fixed in (0, 1, 2):
                self._now_fixed = i
                self.qs.setValue("music/now", i)
            self.look = i
            self.qs.setValue("music/look", i)
            if self._started:
                self._show_look()
            access.announce(self, f"{LOOKS[i]} look")

    def fix_now(self, kind: int):
        """Which now playing: -1, that of the look."""
        self._now_fixed = kind
        self.qs.setValue("music/now", kind)
        if self.in_now:
            self._show_look()

    def stage_failed(self, why: str):
        self._stage_bad = True
        self.tell("The Stage can't be drawn on this PC's graphics. Back to Library.")
        if self.look == 2:
            self.look = 0
            self.qs.setValue("music/look", 0)
        if self._now_fixed == 2:
            self._now_fixed = -1
        QTimer.singleShot(0, self._show_look)

    def toggle_now(self):
        self.in_now = not self.in_now
        self._show_look()

    def leave(self) -> bool:
        """Escape: closes what's open. Says whether there was something."""
        if self.fxpanel is not None and self.fxpanel.is_open:
            self.fxpanel.close_panel()
            return True
        if self.qpanel is not None and self.qpanel.is_open:
            self.qpanel.close_panel()
            return True
        if self.in_now:
            self.toggle_now()
            return True
        v = self.stack.currentWidget()
        if isinstance(v, StageLook) and v.flow.open:
            v.flow.up()
            return True
        return False

    def toggle_lyrics(self):
        from . import now
        if not self.in_now:
            self.in_now = True
            self._show_look()
            v = self.stack.currentWidget()
            if isinstance(v, now.NowLibrary):
                v.show_view(0)
            return
        v = self.stack.currentWidget()
        if isinstance(v, now.NowLibrary):
            v.show_view(0 if v.views.currentIndex() else 1)
        elif isinstance(v, now.NowStage):
            v.lyrics.setVisible(not v.lyrics.isVisible())
        else:
            self.toggle_now()

    def toggle_queue(self):
        if self.qpanel is None:
            self.qpanel = QueuePanel(self)
        if self.fxpanel is not None:
            self.fxpanel.close_panel()
        self.qpanel.toggle()

    def toggle_fx(self):
        if self.fxpanel is None:
            from .fxpanel import FxPanel
            self.fxpanel = FxPanel(self)
        if self.qpanel is not None:
            self.qpanel.close_panel()
        self.fxpanel.toggle()
        self.player.settingsChanged.emit("fx")

    def queue_panel_open(self) -> bool:
        """Either of the panels at the right."""
        return any(p is not None and p.is_open for p in (self.qpanel, self.fxpanel))

    def focus_search(self):
        if self.in_now:
            self.toggle_now()
        v = self.stack.currentWidget()
        s = getattr(v, "search", None) or getattr(v, "filter", None)
        if s is not None:
            s.setFocus(Qt.ShortcutFocusReason)
            s.selectAll()

    def _refresh(self, what: str = "library"):
        for k, v in self.views.items():
            if k.startswith("look"):
                if v.isVisible():
                    v.refresh(what)
                else:
                    v._stale = True

    # ------------------------------------------------------------------ playing
    def play(self, rows, at: int = 0, source: str = "", chosen=None, start: float = 0.0):
        """chosen: True when the song at `at` was picked itself (double-click, Enter): it plays even if it never plays by itself.
        start: seconds into it"""
        self._radio_queue = False
        self._pool = []
        self.player.play(rows, at, source or self.browse.title(), chosen, start)

    def play_album(self, album: int):
        rows = self.lib.album_songs(album)
        if rows:
            self.play(rows, 0, db.LIKED_NAME if album == db.LIKED else rows[0].album)

    def play_shuffled(self, rows):
        rows = list(rows)
        if not self.player.queue.shuffle:
            random.shuffle(rows)
            self.play(rows, 0)
        else:
            self.play(rows, random.randrange(len(rows)))

    # ------------------------------------------------------------------ more ways to shuffle (the shuffle buttons' right button)
    def shuffle_from(self, ids, title: str, add: bool = False) -> int:
        """These songs shuffled, as the shuffle is set (and it's turned on): some now, the rest as the queue comes to its end, so
        each comes once before any comes again. add: after what's in the queue, which stays as it is."""
        pool = list(dict.fromkeys(ids))
        if not pool:
            self.tell("There are no songs in what was chosen.")
            return 0
        pl = self.player
        n = len(pool)
        if add and pl.queue.items:
            rows = shuffles.rows_of(self.lib, shuffles.take(self.lib, pool, shuffles.FIRST, pl.queue.balance))
            pl.add(pl.queue.mixed(rows))
            keep = self._pool if self._pool_serial == pl.queue.serial else []
            have = set(pool)
            self._pool, self._pool_serial = pool + [i for i in keep if i not in have], pl.queue.serial
            self.tell(f"{count(n, 'song')} added to the queue, shuffled.")
            return n
        if not pl.queue.shuffle:
            pl.set_shuffle(True)
        rows = shuffles.rows_of(self.lib, shuffles.take(self.lib, pool, shuffles.FIRST, pl.queue.balance))
        self.play(rows, -1, title)
        self._pool, self._pool_serial = pool, pl.queue.serial
        return n

    def shuffle_everything(self):
        """Every song on this PC, shuffled"""
        if self.shuffle_from(shuffles.every_song(self.lib), "Every song, shuffled") == 0:
            self.tell("There are no songs yet: Music → Where to look for music….")

    def pick_to_shuffle(self, kind: str = "albums"):
        """Albums, artists, genres, folders, playlists or decades, chosen, then their songs shuffled"""
        from .shuffle_window import ShufflePicker
        dlg = ShufflePicker(self, kind)
        if dlg.exec() == QDialog.Accepted and dlg.picks_made():
            self.shuffle_from(dlg.ids, dlg.title_for(), dlg.adding)
        dlg.deleteLater()

    def shuffle_shown(self):
        """What the look shows now: the album, artist, genre, folder or playlist that's open, as it's searched"""
        where, args, _ = self.browse.where()
        self.shuffle_from(self.lib.ids(where, args), self.browse.title())

    def surprise(self):
        """Surprise me: one song from anywhere, played now; the queue goes on after it as it was"""
        pl = self.player
        now = pl.now()
        row, way = shuffles.surprise(self.lib, self.surprise_how, {now.id} if now is not None else set())
        if row is None:
            self.tell("There are no songs yet: Music → Where to look for music….")
            return
        if pl.queue.items:
            pl.add([row], soon=True)
            pl.play_at(pl.queue.at + 1)
        else:
            self.play([row], 0, "Surprise me")
        if way != self.surprise_how:
            first = {"never": "Every song has been played", "month": "Every song was heard this month",
                     "week": "Every song was heard this week"}.get(self.surprise_how, "")
            then = {"month": "one not heard this month", "week": "one not heard this week", "any": "any song"}.get(way, "any song")
            if first:
                self.tell(f"{first}: {then}, then.")

    def set_surprise(self, how: str):
        if how in dict(shuffles.SURPRISE):
            self.surprise_how = how
            self.qs.setValue("music/surprise", how)
            self.player.settingsChanged.emit("surprise")

    def _more_from_pool(self) -> list:
        q = self.player.queue
        ids = shuffles.take(self.lib, self._pool, shuffles.MORE, q.balance if q.shuffle else "songs")
        rows = shuffles.rows_of(self.lib, ids)
        return q.mixed(rows) if q.shuffle else rows

    def shuffle_menu(self, at: QPoint):
        """The shuffle buttons' right button"""
        m = QMenu(self)
        self.fill_shuffle(m)
        m.exec(at)

    def fill_shuffle(self, m: QMenu):
        """Shuffle on or off and how, the bigger shuffles, Surprise me: the shuffle buttons' menu, and the top of Shuffle and radio"""
        pl = self.player
        a = m.addAction("Shuffle", lambda: pl.set_shuffle(not pl.queue.shuffle))
        a.setCheckable(True)
        a.setChecked(pl.queue.shuffle)
        a.setShortcut("Ctrl+Shift+H")
        g = QActionGroup(m)
        for kind, text in (("songs", "Shuffle by song"), ("albums", "Shuffle by album"), ("artists", "Shuffle by artist")):
            a = m.addAction(text, lambda k=kind: pl.set_balance(k))
            a.setCheckable(True)
            a.setChecked(pl.queue.balance == kind)
            g.addAction(a)
        m.addSeparator()
        m.addAction("Shuffle every song on this PC", self.shuffle_everything)
        m.addAction("Shuffle chosen albums…", lambda: self.pick_to_shuffle("albums"))
        within = m.addMenu("Shuffle within")
        title = self.browse.title()
        if self.browse.kind not in ("albums", "songs") or self.browse.album:
            shown = title
            if self.browse.album:
                r = self.lib.db.execute("SELECT title FROM albums WHERE id=?", (self.browse.album,)).fetchone()
                shown = str(r[0]) if r and r[0] else title
            within.addAction(f"What's open: {shown}".replace("&", "&&"), self.shuffle_shown)
            within.addSeparator()
        for kind, text in shuffles.KINDS[1:]:
            within.addAction(f"Chosen {text.lower()}…", lambda k=kind: self.pick_to_shuffle(k))
        m.addSeparator()
        a = m.addAction("Surprise me", self.surprise)
        a.setShortcut("Ctrl+Shift+J")
        how = m.addMenu("Surprise me plays")
        g = QActionGroup(how)
        for key, text in shuffles.SURPRISE:
            a = how.addAction(text, lambda k=key: self.set_surprise(k))
            a.setCheckable(True)
            a.setChecked(self.surprise_how == key)
            g.addAction(a)

    def shuffle_ids(self, ids, title: str):
        if ids:
            ids = random.sample(ids, min(len(ids), 2000))
            got = self.lib.rows(ids)
            self.player.play([got[i] for i in ids if i in got], 0, title)

    def show_song(self, r=None):
        """The song playing (or r) in the look that's open: its album opened (Library), picked (Studio) or flown to (Stage),
        and the song chosen in it. One without an album (a sound, say): its folder."""
        r = r if r is not None else self.player.now()
        if r is None:
            return
        r = self.lib.by_path(r.path, r.sub or 0) or r     # as the library has it now: a queue keeps its own copy
        if r.album_id:
            self.go("album", r.album_id)
        else:
            self.go("folder", os.path.dirname(r.path))
        v = self.stack.currentWidget()
        if hasattr(v, "show_song"):
            QTimer.singleShot(0, self, lambda: v.show_song(r))   # once the look has what's chosen in it

    def hold(self, rows, on: bool):
        """Songs that never play by themselves (on), or may again: what was waiting for them in the queue leaves it"""
        rows = [r for r in rows if r is not None]
        if not rows:
            return
        self.lib.hold(rows, on)
        q, gone = self.player.queue, 0
        if on:
            places = [i for i in range(q.at + 1, len(q.items)) if self.lib.is_held(q.items[i])]
            if places:
                gone = len(places)
                self.player.remove(places)
        name = f"“{rows[0].title}”" if len(rows) == 1 else count(len(rows), "song")
        if on:
            self.tell(f"{name} {'plays' if len(rows) == 1 else 'play'} only when you choose {'it' if len(rows) == 1 else 'them'} now"
                      + (f"; {'it' if gone == 1 else count(gone, 'song')} left the queue." if gone else "."))
        else:
            self.tell(f"{name} can play by {'itself' if len(rows) == 1 else 'themselves'} again.")
        self.player.ratingChanged.emit()          # the lists show the mark
        self.browse.changed.emit("library")       # the section of them comes or goes

    def copies_rules(self) -> dict:
        """What makes two songs one (Settings, Music): shown once, the others under it"""
        g = lambda k, d=True: self.qs.value("music/copies_" + k, d, type=bool)
        return {"on": g("on"), "name": g("name"), "wave": g("wave"), "size": g("size")}

    def set_copies(self, key: str, on: bool):
        """copies_on, copies_name, copies_wave, copies_size"""
        self.qs.setValue("music/" + key, bool(on))
        self.lib.copies = self.copies_rules()
        self.browse.changed.emit("library")

    def go(self, kind: str, value):
        if self.in_now:
            self.in_now = False
        if kind == "album":
            self.browse.set_text("")
            self.browse.chips.clear()
            if self.browse.kind not in ("albums", "artist", "genre"):
                self.browse.go("albums")
            self.browse.songs = False
            self.browse.album = 0
            self._show_look()
            self.browse.set_album(value)
            v = self.stack.currentWidget()
            if isinstance(v, StageLook):
                v.map.fly(value)
            elif isinstance(v, StudioLook):
                self.browse.picks.update(genre="", artist="", album=str(value))
                v.refresh()
            elif isinstance(v, LibraryLook):
                v.refresh()
                v.grid.open_id(value)
        else:
            if kind == "artist":
                who = tags.split_artists([str(value)])
                value = who[0] if who else value
            self.browse.set_text("")
            self.browse.go(kind, value)
            self._show_look()

    def _on_song(self):
        r = self.player.now()
        self.wave = b""
        if r is not None and (r.id or 0) >= 0:      # not an audiobook's part: hours of talking aren't worked out
            w = self.lib.wave(r.path, r.sub)
            if w and w[0]:
                self.wave = w[0]
                if r.lufs is None and w[1] is not None:
                    r.lufs, r.true_peak = w[1], w[2]
            if (not (w and w[0]) or not self.lib.worked_out(r.path, r.sub)) and self.player.playing:
                self.analyzer.want(r)
            nxt = self.player.queue.following()
            if self.player.playing and nxt >= 0 and (self.player.queue.items[nxt].id or 0) >= 0:
                n = self.player.queue.items[nxt]
                if not self.lib.wave(n.path, n.sub) or not self.lib.worked_out(n.path, n.sub):
                    self.analyzer.want(n, False)
                if self.remaster_wanted() and self.lib.remastered(n.path, n.sub) is None:
                    self.remaster_scan.want(n.path, n.sub, n.begin, n.finish, n.duration, False)
        self._remaster_song()
        self._stems_song()
        self.player.waveChanged.emit()
        self.stateChanged.emit()

    # ------------------------------------------------------------------ Remaster
    def remaster_wanted(self) -> bool:
        """Whether Remaster is among the enhancements and on"""
        fx = self.player.fx
        x = fx.get(remaster.fx.REMASTER)
        return x is not None and x.on and fx.on

    def remaster_for(self, path: str, sub: int):
        """Remaster's processors for a song, by strength: for playing it, or exporting it"""
        found = self.lib.remastered(path, sub)
        rules = self.remaster_rules
        return lambda strength: remaster.plan(found, rules, strength).parts

    def remaster_now(self) -> tuple[dict | None, remaster.Plan | None]:
        """What Remaster found in the song playing, and does with it: (None, None) before it's been looked at"""
        r = self.player.now()
        if r is None:
            return None, None
        found = self.lib.remastered(r.path, r.sub)
        if found is None:
            return None, None
        x = self.player.fx.get(remaster.fx.REMASTER)
        return found, remaster.plan(found, self.remaster_rules, x.values[0] / 100 if x else .6)

    def set_remaster_rules(self, rules: dict):
        self.remaster_rules = dict(rules)
        self.qs.setValue("music/remaster_rules", remaster.rules_text(self.remaster_rules))
        self._remaster_song()

    def _remaster_song(self):
        """The song playing changed, or what Remaster knows of it: its processors go to the engine"""
        r = self.player.now()
        fx = self.player.fx
        if r is None or (r.id or 0) < 0:      # an audiobook plays as it is
            fx.remaster = lambda strength: []
        else:
            if self.remaster_wanted() and self.lib.remastered(r.path, r.sub) is None:
                self.remaster_scan.want(r.path, r.sub, r.begin, r.finish, r.duration)
            fx.remaster = self.remaster_for(r.path, r.sub)
        if self.remaster_wanted():
            fx.apply()
        self.remasterChanged.emit()

    def _on_remastered(self, path, sub, duration, found):
        try:
            self.lib.set_remastered(path, sub, duration, found)
        except sqlite3.Error:
            return
        r = self.player.now()
        if r is not None and (r.path, r.sub) == (path, sub):
            self._remaster_song()

    # ------------------------------------------------------------------ Stems
    def stem_gains(self, heard: bool = True) -> list[float] | None:
        """How loud each part of a song plays (drums, bass, the rest, vocals), or None: songs play as they are. `heard`: as
        they're heard now (not while the enhancements are held off to compare); otherwise as they're set."""
        f = self.player.fx
        items = f.active() if heard else [x for x in f.items if x.on] if f.on else []
        return enhance.stem_gains(items) if stems.available() else None

    def stems_for(self, row):
        """(file, pan) when a song plays from its stems now, or None: for playing it, or exporting it"""
        g = self.stem_gains()
        if g is None or row is None:
            return None
        f = stems.cached(row.path, getattr(row, "sub", 0) or 0, getattr(row, "begin", 0.0) or 0.0, getattr(row, "finish", 0.0) or 0.0)
        return (f, stems.pan(g)) if f else None

    def _next_row(self):
        at = self.player.queue.following()
        return self.player.queue.items[at] if 0 <= at < len(self.player.queue.items) else None

    def _stems_song(self):
        """What's on changed, or the song, or stems were split: the song playing and the next play from their stems or not,
        and those that want them and haven't got them are split (the one playing first)"""
        self._stems_timer.stop()
        p = self.player
        g = self.stem_gains(False)
        want = []
        for i, r in enumerate((p.now(), self._next_row())):
            if r is None or (i and r is p.now()):
                continue
            p._stems(r)
            if g is not None and p.playing and (r.id or 0) >= 0 and (i == 0 or self.stems_rules["ahead"][0]) and not stems.have(r.path, r.sub or 0, r.begin or 0.0, r.finish or 0.0):
                want.append(stems.Want(r.path, r.sub or 0, r.begin or 0.0, r.finish or 0.0, r.duration or 0.0))
        self.splitter.want(want)
        self.stemsChanged.emit()

    def _on_split(self, path, sub, file):
        self._split_shown = -1
        if any(r is not None and (r.path, r.sub or 0) == (path, sub) for r in (self.player.now(), self._next_row())):
            self._stems_song()
        else:
            self.stemsChanged.emit()

    def _on_split_progress(self, path, sub, done):
        if int(done * 100) != self._split_shown:
            self._split_shown = int(done * 100)
            self.stemsChanged.emit()

    def stems_now(self) -> str:
        """How the song playing stands with its stems, in words (for the enhancements)"""
        if not stems.available():
            return "Stems aren't part of this copy of Lyrelight."
        r = self.player.now()
        if r is None:
            return "Each song is split as it plays."
        if self.stem_gains(False) is None:
            return "Nothing is set louder or softer: the song plays as it is."
        key = (r.path, r.sub or 0)
        if stems.have(r.path, r.sub or 0, r.begin or 0.0, r.finish or 0.0):
            return "Playing from its stems."
        if self.splitter.busy_with(*key):
            return f"Splitting this song… {int(self.splitter.done * 100)} %. Until then it plays as it is."
        if key in self.splitter.failed:
            return self.splitter.failed[key]
        if self.splitter.waiting(*key):
            return "Waiting to be split. Until then it plays as it is."
        return "It plays as it is."

    def set_stems_rules(self, rules: dict):
        self.stems_rules.clear()
        self.stems_rules.update(rules)      # the splitter has this very dict
        self.qs.setValue("music/stems_rules", stems.rules_text(self.stems_rules))
        self.splitter.failed.clear()
        self._stems_song()

    def forget_stems(self) -> int:
        """All stems kept go, but those of the song playing and the next; returns how many"""
        keep = {f for f in (self.stems_for(r) for r in (self.player.now(), self._next_row())) if f}
        return stems.forget_all({f for f, _ in keep})

    # ------------------------------------------------------------------ song radio
    def space(self) -> radio.Space:
        if self._space is None or self._space_old:
            self._space, self._space_old = radio.Space(self.lib.likeness()), False
        return self._space

    def _when_worked_out(self, rows, then) -> bool:
        """True if these songs were worked out; else they're worked out first (now, whether the PC is idle or not), then then()"""
        missing = [r for r in rows if not self.lib.worked_out(r.path, r.sub)]
        if not missing:
            return True
        self._waiting_radio = ([(r.path, r.sub) for r in missing], then)
        for r in missing[:6]:
            self.analyzer.want(r)
        self.tell("Listening to " + (f"“{missing[0].title}”" if len(missing) == 1 else count(len(missing), "song")) + " first…")
        return False

    def _radio_ready(self) -> bool:
        n = len(self.space())
        if n < radio.LEAST:
            self.tell(f"Only {count(n, 'song')} worked out so far: song radio needs more. They're worked out while the PC is idle, "
                      "or all now in Settings → Music.")
            return False
        return True

    def start_radio(self, rows, mood: str = ""):
        """Songs like these (calmer, livelier), played from the first of them; the queue goes on by itself"""
        rows = [r for r in rows if r.id][:20]
        if not rows or not self._when_worked_out(rows, lambda: self.start_radio(rows, mood)) or not self._radio_ready():
            return
        sp = self.space()
        got = radio.similar(sp, [r.id for r in rows], 30, mood, avoid=self._recently_played(), last_artists=[tags.sort_key(rows[-1].artist)])
        found = self.lib.rows(got)
        more = [found[i] for i in got if i in found]
        if not more:
            self.tell("No songs like that were found.")
            return
        title = rows[0].title if len(rows) == 1 else count(len(rows), "song")
        self.play(rows[:1] + more if len(rows) == 1 else more, 0,
                  f"Song radio: like “{title}”" + (", but " + mood if mood else ""), True if len(rows) == 1 else None)
        self._radio_queue = True

    def start_path(self, a, b):
        """From one song to another, each step a little more like the last"""
        if not a.id or not b.id or not self._when_worked_out([a, b], lambda: self.start_path(a, b)) or not self._radio_ready():
            return
        got = radio.path(self.space(), a.id, b.id, 10)
        found = self.lib.rows(got)
        rows = [found[i] for i in got if i in found]
        if len(rows) > 2:
            self.play(rows, 0, f"A path from “{a.title}” to “{b.title}”")

    def fill_order(self, m: QMenu):
        """The Music menu's Shuffle and radio: kept in step with Settings"""
        self.fill_shuffle(m)
        m.addSeparator()
        a = m.addAction("When the queue ends, go on with songs like the last ones", lambda: self.set_go_on(not self.go_on_on))
        a.setCheckable(True)
        a.setChecked(self.go_on_on)
        now = self.player.now()
        m.addSeparator()
        for text, mood in (("Song radio from the song playing", ""), ("Like it, but calmer", "calmer"), ("Like it, but livelier", "livelier")):
            a = m.addAction(text, lambda mood=mood: self.start_radio([self.player.now()], mood) if self.player.now() is not None else None)
            a.setEnabled(now is not None and bool(now.id))

    def set_go_on(self, on: bool):
        self.go_on_on = bool(on)
        self.qs.setValue("music/go_on", self.go_on_on)
        self.player._plan_next()
        self.discoverChanged.emit()

    def _recently_played(self, hours: float = 3.0) -> set[int]:
        try:
            return {r[0] for r in self.lib.db.execute("SELECT s.id FROM plays p JOIN songs s ON s.path = p.path AND s.sub = p.sub WHERE p.at > ?",
                                                      (time.time() - hours * 3600,))}
        except Exception:
            return set()

    def _go_on(self) -> list:
        """The queue has come to its last song: more of a big shuffle; or ten more like the last ones played, when asked to go on
        (or it's a radio)"""
        q = self.player.queue
        if self._pool and self._pool_serial == q.serial:
            return self._more_from_pool()
        if q.repeat != "off" or not (self.go_on_on or self._radio_queue):   # repeating it comes first
            return []
        last = [r for r in q.items[max(0, q.at - 4):q.at + 1] if r.id]
        sp = self.space()
        if len(sp) < radio.LEAST or not any(r.id in sp.at for r in last):
            return []
        got = radio.similar(sp, [r.id for r in last if r.id in sp.at][-3:], 10, avoid={r.id for r in q.items} | self._recently_played(),
                            last_artists=[tags.sort_key(r.artist) for r in last[-2:]])
        found = self.lib.rows(got)
        return [found[i] for i in got if i in found]

    def _may_discover(self) -> bool:
        """Whether the library's songs may be worked out now (asked from the worker's thread too)"""
        if self.discover_now:
            return True
        if not self.discover_on or (self.discover_battery and analysis.on_battery()):
            return False
        return analysis.idle_seconds() >= self.discover_idle * 60

    def set_discover(self, key: str, value):
        setattr(self, "discover_" + key, value)
        self.qs.setValue("music/discover_" + key, value)
        self.analyzer.poke()

    def discover_all(self, on: bool = True):
        """Works out every song now, whether the PC is idle or not, until all are done or this is called with False"""
        self.discover_now = bool(on)
        self.analyzer.poke()
        self.discoverChanged.emit()

    def _on_discovered(self):
        if self.discover_now and not self.analyzer.busy and not self.lib.unanalysed(1):
            self.discover_now = False
            self.tell("Every song is worked out")
        self.discoverChanged.emit()
        self.analyzer.poke()

    def _on_wave(self, path, sub, duration, data, lufs, peak, traits):
        try:
            if data is not None:
                self.lib.set_wave(path, sub, 0.0, data, lufs, peak)
            self.lib.set_traits(path, sub, duration, traits)
        except Exception:
            pass
        if traits is not None:
            self._space_old = True
            w = self._waiting_radio
            if w is not None and all(self.lib.worked_out(*u) for u in w[0]):
                self._waiting_radio = None
                QTimer.singleShot(0, w[1])
            for r in self.player.queue.items:
                if r.path == path and r.sub == sub:
                    r.abpm, r.akey, r.energy = round(traits.bpm, 2) if traits.bpm else None, traits.key_name, round(traits.energy, 4)
            pl = self.player
            nxt = pl.queue.items[pl._next_at] if pl.automix and pl.playing and 0 <= pl._next_at < len(pl.queue.items) else None
            now = pl.now()
            if nxt is not None and pl.mix_plan is None and any(x is not None and (x.path, x.sub) == (path, sub) for x in (now, nxt)):
                pl._plan_next()  # AutoMix can plan the change now
            self.traitsFound.emit(path, sub)
        if data is None:
            return
        for r in self.player.queue.items:
            if r.path == path and r.sub == sub:
                r.lufs, r.true_peak = lufs, peak
        r = self.player.now()
        if r is not None and (r.path, r.sub) == (path, sub):
            self.wave = data
            self.player.waveChanged.emit()

    def _on_color(self, name, color):
        try:
            self.lib.db.execute("UPDATE albums SET color=? WHERE cover=? AND color=''", (color, name))
        except Exception:
            pass

    # ------------------------------------------------------------------ files from outside
    def open_files(self, files: list[str], play: bool = True):
        """Songs and folders of songs, whether they're in the library or not."""
        self._open_token += 1
        token = self._open_token
        known = {os.path.normcase(r.path) for r in ()}

        def work():
            found: list[str] = []
            for f in files:
                if os.path.isdir(f):
                    for d, subs, names in os.walk(f):
                        subs.sort(key=str.casefold)
                        found += [os.path.join(d, n) for n in sorted(names, key=str.casefold) if n.rpartition(".")[2].lower() in tags.TYPES]
                        if len(found) > 5000:
                            break
                else:
                    found.append(f)
            songs = [tags.read(p) for p in found[:5000]]
            try:
                self._opened.emit(token, songs, play)
            except RuntimeError:
                pass
        del known
        threading.Thread(target=work, daemon=True).start()

    def _on_opened(self, token, songs, play):
        if token != self._open_token:
            return
        rows = []
        for s in songs:
            got = self.lib.songs("s.path=? COLLATE NOCASE", (s.path,), "s.sub")
            rows += got or [self._row(s)]
        if not rows:
            return
        if play:   # files opened: each was chosen
            self.player.play(rows, 0, os.path.basename(os.path.dirname(rows[0].path)), "all")
        else:
            self.player.add(rows, chosen="all")
            self.tell(f"{count(len(rows), 'song')} added to the queue")

    @staticmethod
    def _row(s: tags.Song) -> db.Row:
        v = {k: None for k in db.Row.__slots__}
        v.update(id=0, path=s.path, sub=0, title=s.title, artist=s.artist, album_id=0, disc=s.disc, track=s.track, duration=s.duration, begin=0.0, finish=0.0, codec=s.codec, rate=s.rate,
                 bits=s.bits, channels=s.channels, bitrate=s.bitrate, lossless=int(s.codec in tags.LOSSLESS), year=s.year, genre="; ".join(s.genres), composer=s.composer, gain=s.gain,
                 peak=s.peak, album_gain=s.album_gain, album_peak=s.album_peak, bpm=s.bpm, mkey=s.key, rating=s.rating, fav=0, plays=0, last=0, added=0, lyrics=int(bool(s.lyrics)),
                 work=s.work, movement=s.movement, conductor=s.conductor, error=s.error, album=s.album, album_artist=s.albumartist, cover="", color="",
                 lyricist=s.lyricist, movement_no=s.movement_no, movements=s.movements, tracks=s.tracks)
        return db.Row([v[k] for k in db.Row.__slots__])

    def dragEnterEvent(self, e):
        if any(u.isLocalFile() for u in e.mimeData().urls()) and e.source() is None:
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        music = [f for f in files if os.path.isdir(f) or f.rpartition(".")[2].lower() in tags.TYPES]
        if music:
            e.acceptProposedAction()
            self.open_files([os.path.normpath(f) for f in music], not (e.modifiers() & Qt.ControlModifier))
        else:
            e.ignore()

    # ------------------------------------------------------------------ folders and scans
    @property
    def folders(self) -> list[str]:
        v = self.qs.value("music/folders", None)
        if v is None:
            m = QStandardPaths.writableLocation(QStandardPaths.MusicLocation)
            return [os.path.normpath(m)] if m and os.path.isdir(m) else []
        try:
            return [str(x) for x in json.loads(v) if isinstance(x, str)] if isinstance(v, str) else []
        except ValueError:
            return []

    def set_folders(self, folders: list[str]):
        out: list[str] = []
        for f in folders:
            f = os.path.normpath(f)
            if os.path.normcase(f) not in [os.path.normcase(o) for o in out]:
                out.append(f)
        self.qs.setValue("music/folders", json.dumps(out, ensure_ascii=False))

    @property
    def whole_pc(self) -> bool:
        return bool(self.qs.value("music/whole_pc", False, type=bool))

    @property
    def leave_out(self) -> bool:
        """A scan of the whole PC leaves out programs, games, hidden folders and Windows. Usually it leaves out nothing."""
        return bool(self.qs.value("music/leave", False, type=bool))

    def rules(self) -> tuple[float, float, int]:
        """(the seconds a sound file must last to be music here, 0 for any; how alike the names of albums and folders that are put
        together must be, 0 for not at all; the songs an album needs to be one of its own, 0 for any). Settings, Music."""
        q = self.qs
        least = max(1.0, float(q.value("music/least", db.LEAST, type=float))) if q.value("music/least_on", True, type=bool) else 0.0
        share = min(100, max(50, int(q.value("music/alike", round(db.alike.SHARE * 100), type=int)))) / 100 if q.value("music/alike_on", True, type=bool) else 0.0
        small = min(50, max(2, int(q.value("music/gather", db.SMALL, type=int)))) if q.value("music/gather_on", True, type=bool) else 0
        return least, share, small

    def set_rule(self, key: str, value):
        """least_on, least (seconds), alike_on, alike (percent), gather_on, gather (songs). Kept at once, used once they've stopped
        changing for a moment."""
        self.qs.setValue("music/" + key, value)
        self._rules_soon.start()

    def set_titles(self, on: bool):
        """Works from titles (Settings, Music): the songs it can change are read again, at once."""
        on = bool(on)
        self.qs.setValue("music/titles_on", on)
        if on == tags.WORKS_FROM_TITLES:
            return
        tags.WORKS_FROM_TITLES = on
        self._stop_scan()
        try:
            self.lib.reread_titled()
        except sqlite3.OperationalError:  # the scan that was stopped still has the file for a moment: the full read does it
            self.rescan(True)
            return
        self.rescan()

    def _use_rules(self):
        least, share, small = self.rules()
        if (least, share, small) == (self.lib.least, self.lib.share, self.lib.small):
            return
        busy = self.scanning
        self._stop_scan()   # it has the rules it began with
        more = False
        try:
            more = self.lib.set_rules(least, share, small)
        except sqlite3.OperationalError:  # the scan that was stopped still has the file for a moment: the next scan's tidy does it
            self.lib.least, self.lib.share, self.lib.small, more = least, share, small, True
        if more or busy:
            self.rescan(asked=more)
        self._refresh("library")

    def set_sources(self, folders: list[str], whole_pc: bool, leave: bool):
        """Where to look. What's no longer covered leaves the library; its ratings are kept."""
        self.set_folders(folders)
        self.qs.setValue("music/whole_pc", whole_pc)
        self.qs.setValue("music/leave", leave)
        self.qs.setValue("music/last_full", 0)
        self.rescan()
        if not self.folders and not whole_pc:
            for (p,) in self.lib.db.execute("SELECT path FROM songs UNION SELECT path FROM books").fetchall():
                self.lib.drop(p)
            self.lib.db.execute("DELETE FROM files")
            self.lib.tidy()
        self._refresh("library")

    def add_folder(self):
        d = QFileDialog.getExistingDirectory(self.window(), "Folder with music", self.folders[-1] if self.folders else "")
        if d:
            self.set_folders(self.folders + [d])
            self.rescan()

    def edit_folders(self):
        FoldersDialog(self).exec()

    def scan_pc(self):
        """Looks on every internal and USB drive, now and from now on."""
        new = not self.whole_pc
        self.qs.setValue("music/whole_pc", True)
        self.rescan()
        if new:
            self._refresh("library")

    def look_again(self):
        """By itself: the whole PC only now and then, otherwise the folders with music."""
        try:
            last = float(self.qs.value("music/last_full", 0) or 0)
        except (TypeError, ValueError):
            last = 0.0
        self.rescan(light=self.whole_pc and 0 <= time.time() - last < FULL_EVERY, asked=False)

    def rescan(self, full: bool = False, light: bool = False, asked: bool = True):
        """full: read the tags of every file anew. light: of the rest of the PC, only the folders something was found in."""
        self._stop_scan()
        if not self.folders and not self.whole_pc:
            return
        self._token += 1
        token = self._token
        self._again, self._asked = (full, light, asked), asked
        job = {"db": self.lib.file, "folders": self.folders, "covers": self.covers.folder, "full": full, "background": not asked,
               "whole": self.whole_pc, "leave": self.leave_out, "light": light, "least": self.lib.least, "share": self.lib.share,
               "small": self.lib.small, "titles": tags.WORKS_FROM_TITLES}
        try:
            self._proc = subprocess.Popen(scan.worker_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                          creationflags=media.CREATE_NO_WINDOW | media.BELOW_NORMAL)
        except OSError:
            return
        self.scanning = True
        self._last_scan = time.monotonic()
        proc = self._proc

        def read():
            try:
                proc.stdin.write(json.dumps(job).encode("ascii") + b"\n")
                proc.stdin.flush()
                for line in proc.stdout:
                    self._scanned.emit(token, json.loads(line))
            except (OSError, ValueError, RuntimeError, TypeError):
                pass
            try:
                proc.stdin.close()
            except OSError:
                pass
            proc.stdout.close()
            proc.wait()
            try:
                self._scanned.emit(token, {"over": proc.returncode})
            except (RuntimeError, TypeError):  # the window is gone
                pass
        threading.Thread(target=read, daemon=True).start()
        self._seen_timer.start()
        self._scan_text("Looking for music…")

    def stop_scan(self):
        """Ends it where it is. What was found is kept."""
        p = self._proc
        if p is not None and self.scanning:
            self._scan_text("Stopping…")
            try:
                p.stdin.write(b"stop\n")
                p.stdin.flush()
            except (OSError, ValueError):
                self._stop_scan()

    def _stop_scan(self):
        """At once."""
        if self._proc is not None:
            self._token += 1
            try:
                self._proc.kill()
            except OSError:
                pass
            self._proc = None
        self._scan_over()

    def _scan_over(self):
        self._seen_timer.stop()
        if self.scanning:
            self.scanning = self.scan_seen = False
            self._scan_text("")

    def _scan_takes_long(self):
        if self.scanning:
            self.scan_seen = True
            self.scanChanged.emit()

    def _scan_text(self, t: str):
        self.scan_text = t
        self.scanChanged.emit()

    def _on_scan(self, token, msg):
        if token != self._token:
            return
        if "at" in msg:
            if self.scan_text != "Stopping…":
                self._scan_text(f"Looking for music…   {msg['n']:,} found   ·   {msg['at']}")
        elif "batch" in msg:
            if not self._changes.isActive():
                self._changes.start()
        elif "covers" in msg:
            if not self._changes.isActive():
                self._changes.start()
        elif "end" in msg:
            e = msg["end"]
            self._missing = e["missing"]
            self._scan_over()
            full, light, _ = self._again
            if self.whole_pc and not light and not e["stopped"]:
                self.qs.setValue("music/last_full", int(time.time()))
            if e["new"] or e["gone"] or not self._seen_once or e["stopped"]:
                self._refresh("library")
            self._seen_once = True
            if e["missing"] and e["songs"] == 0:
                self.tell(f"The folder {e['missing'][0]} isn't there.")
            elif not full:
                bits = [f"{e['new']:,} new or changed" if e["new"] else "", f"{e['gone']:,} no longer there" if e["gone"] else ""]
                bits = ", ".join(b for b in bits if b)
                if self._asked and (self.whole_pc or bits):
                    n = e["sounds"]
                    self.tell(("Stopped. " if e["stopped"] else "") + (f"Music: {bits}" if bits else "Nothing new") + (f". Short ones and those of programs are in Sounds: {n:,}" if n and e["new"] else ""))
                elif bits:
                    self.told.emit(f"Music: {bits}")
        elif "over" in msg:
            if self.scanning:  # it ended without saying so: the file it was reading is left out the next time
                self._scan_over()
                self._crashes += 1
                if msg["over"] and self._crashes < 6:
                    QTimer.singleShot(400, lambda a=self._again: self._proc is None and self.rescan(*a))
            self._proc = None

    _seen_once = False
    _crashes = 0
    _missing: list = []

    # ------------------------------------------------------------------ playlists
    def new_playlist(self, uids, name: str = ""):
        name, ok = QInputDialog.getText(self.window(), "New playlist", "Name:", text=name)
        if ok and name.strip():
            pid = self.lib.new_playlist(" ".join(name.split()))
            self.playlistsChanged.emit()
            if uids:
                self.lib.add_to_playlist(pid, uids)
            self._refresh("library")
            return pid
        return 0

    def add_to_playlist(self, pid: int, rows):
        self.lib.add_to_playlist(pid, [r.uid for r in rows])
        name = next((n for i, n, _ in self.lib.playlists() if i == pid), "")
        self.tell(f"{count(len(rows), 'song')} added to {name}")
        if self.browse.kind == "playlist" and self.browse.value == pid:
            self._refresh("text")

    def remove_from_playlist(self, pid: int, places: list[int]):
        ids = self.lib.playlist_ids(pid)
        gone = set(places)
        keep = [i for k, i in enumerate(ids) if k not in gone]
        rows = self.lib.rows(keep)
        self.lib.set_playlist(pid, [rows[i].uid for i in keep if i in rows])
        self._refresh("text")

    def save_filter(self, text: str):
        text = text.strip()
        if not text:
            self.tell("Write a filter first.")
            return
        try:
            db.compile_filter(text)
        except db.FilterError as e:
            self.tell(str(e))
            return
        name, ok = QInputDialog.getText(self.window(), "Playlist that fills itself", "Name:", text=text[:40])
        if ok and name.strip():
            pid = self.lib.new_playlist(" ".join(name.split()), json.dumps({"filter": text, "order": "artist", "limit": 0}, ensure_ascii=False))
            self.playlistsChanged.emit()
            self._refresh("library")
            self.tell(f"Saved as “{name.strip()}”")
            return pid

    def playlist_menu(self, pid: int, at: QPoint):
        x = next(((n, r) for i, n, r in self.lib.playlists() if i == pid), None)
        if x is None:
            return
        name, rule = x
        m = QMenu(self)
        m.addAction("Play", lambda: self._play_playlist(pid))
        m.addAction("Rename…", lambda: self._rename(pid, name))
        if rule:
            m.addAction("Change the filter…", lambda: self._change_rule(pid, rule))
        m.addAction("Save as file…", lambda: self._export(pid, name))
        m.addSeparator()
        m.addAction("Delete…", lambda: self._delete(pid, name))
        m.popup(at)

    def folder_rows(self, path: str):
        b = Browse(self.qs, self.lib)
        b.kind, b.value = "folder", path
        where, args, _ = b.where()
        return self.lib.songs(where, args, b.song_order(), 20000)

    def folder_menu(self, path: str, at: QPoint):
        name = os.path.basename(path.rstrip("\\")) or path

        def some(f):
            rows = self.folder_rows(path)
            if rows:
                f(rows)
        m = QMenu(self)
        m.addAction("Play", lambda: some(lambda r: self.play(r, 0, name)))
        m.addAction("Play in random order", lambda: some(self.play_shuffled))
        m.addAction("Add to the queue", lambda: some(self.player.add))
        m.addAction("New playlist of it…", lambda: some(lambda r: self.new_playlist([x.uid for x in r], name)))
        m.addSeparator()
        m.addAction("Export as a zip…", lambda: self.zip_folder(path))
        m.addAction("Open in File Explorer", lambda: os.startfile(path) if os.path.isdir(path) else self.tell("This folder isn't there now."))
        key = os.path.normcase(os.path.normpath(path))
        own = [f for f in self.folders if os.path.normcase(os.path.normpath(f)) == key]
        if own:
            m.addAction("Stop looking in this folder", lambda: self.set_sources([f for f in self.folders if f not in own], self.whole_pc, self.leave_out))
        elif not any((key + "\\").startswith(os.path.normcase(os.path.normpath(f)).rstrip("\\") + "\\") for f in self.folders):
            m.addAction("All of it is music", lambda: self.set_sources(self.folders + [path], self.whole_pc, self.leave_out)).setToolTip("Its sounds become songs, too")
        m.popup(at)

    def zip_folder(self, path: str, to: str = ""):
        """Every song in the folder and its subfolders, exported as Export is set (or the files as they are: Settings), into one zip
        where it's asked for (`to`: there, without asking). It works in the background; a strip at the bottom shows how far."""
        from . import folder_zip as fz
        rows = self.folder_rows(path)
        if not rows:
            self.tell("There's no music in this folder now.")
            return
        name = os.path.basename(os.path.normpath(path)) or path
        if not to:
            to, _ = QFileDialog.getSaveFileName(self.window(), "Export the folder as a zip", os.path.join(fz.start_dir(self.qs), fz.safe(name) + ".zip"),
                                                "Zip (*.zip)")
            if not to:
                return
            if not to.lower().endswith(".zip"):
                to += ".zip"
            self.qs.setValue("music/zip_folder", os.path.dirname(os.path.abspath(to)))
        to = os.path.normpath(to)
        what = fz.what(self.qs)
        root, rels = fz.plan(path, [r.path for r in rows])
        st = fz.saved_settings(self.qs) if what == "heard" else None
        songs = [(fz.song_of(self.lib, self.player, r), rel) for r, rel in zip(rows, rels)]
        configure = (lambda e, song=None, st=st: self.player.configure(e, st.eq, st.fx, st.aids, song)) if st is not None else None
        if self.zipper is None:
            self.zipper = fz.Zipper(self)
            self.zip_strip = fz.ZipStrip(self, self.zipper)
        self.zipper.add(fz.Job(path, to, what, songs, root, st, configure))

    def _playlist_rows(self, pid: int):
        old = (self.browse.kind, self.browse.value, self.browse.text, set(self.browse.chips))
        self.browse.kind, self.browse.value, self.browse.text, self.browse.chips = "playlist", pid, "", set()
        try:
            rule = next((r for i, _, r in self.lib.playlists() if i == pid), "")
            if rule:
                where, args, _ = self.browse.where()
                ids = self.lib.ids(where, args, self.browse.song_order())
            else:
                ids = self.lib.playlist_ids(pid)
        finally:
            self.browse.kind, self.browse.value, self.browse.text, self.browse.chips = old
        got = self.lib.rows(ids)
        return [got[i] for i in ids if i in got]

    def _play_playlist(self, pid):
        rows = self._playlist_rows(pid)
        if rows:
            self.player.play(rows, 0, next((n for i, n, _ in self.lib.playlists() if i == pid), ""))

    def _rename(self, pid, name):
        new, ok = QInputDialog.getText(self.window(), "Rename", "Name:", text=name)
        if ok and new.strip():
            self.lib.rename_playlist(pid, " ".join(new.split()))
            self.playlistsChanged.emit()
            self._refresh("library")

    def _change_rule(self, pid, rule):
        text, order, limit = db.rule_text(rule)
        new, ok = QInputDialog.getText(self.window(), "Filter", "Songs that belong to it:", text=text)
        if ok and new.strip():
            try:
                db.compile_filter(new)
            except db.FilterError as e:
                self.tell(str(e))
                return
            self.lib.set_rule(pid, json.dumps({"filter": new.strip(), "order": order, "limit": limit}, ensure_ascii=False))
            self._refresh("library")

    def _delete(self, pid, name):
        if QMessageBox.question(self.window(), "Delete", f"Delete the playlist “{name}”?\n\nThe songs stay where they are.") == QMessageBox.Yes:
            self.lib.delete_playlist(pid)
            self.playlistsChanged.emit()
            if self.browse.kind == "playlist" and self.browse.value == pid:
                self.browse.back = []
                self.browse.go("albums")
            self._refresh("library")

    def _export(self, pid, name):
        f, _ = QFileDialog.getSaveFileName(self.window(), "Save the playlist", "".join(c for c in name if c not in '\\/:*?"<>|') + ".m3u8", "Playlist (*.m3u8)")
        if f:
            self.write_m3u(f, self._playlist_rows(pid))

    def write_m3u(self, f: str, rows):
        try:
            lines = ["#EXTM3U"]
            for r in rows:
                lines += [f"#EXTINF:{round(r.duration or 0)},{r.artist} - {r.title}", r.path]
            with open(f, "w", encoding="utf-8", newline="\n") as h:
                h.write("\n".join(lines) + "\n")
            self.tell("Saved")
        except OSError as e:
            self.tell(f"Couldn't be saved: {e.strerror or e}")

    def import_playlist(self):
        f, _ = QFileDialog.getOpenFileName(self.window(), "Open a playlist", "", "Playlists (*.m3u8 *.m3u)")
        if f:
            self.read_m3u(f)

    def read_m3u(self, f: str) -> int:
        try:
            with open(f, "rb") as h:
                text = tags.decode(h.read(4 << 20))
        except OSError as e:
            self.tell(f"Couldn't be read: {e.strerror or e}")
            return 0
        base = os.path.dirname(os.path.abspath(f))
        files = []
        for line in text.splitlines()[:50000]:
            line = line.strip()
            if line and not line.startswith("#") and "\0" not in line and "://" not in line:
                files.append(os.path.normpath(os.path.join(base, line.replace("/", "\\"))))
        ids = self.lib.find_paths(files)
        rows = self.lib.rows(ids)
        if not ids:
            self.tell("None of its songs are in the library.")
            return 0
        pid = self.lib.new_playlist(os.path.splitext(os.path.basename(f))[0])
        self.lib.add_to_playlist(pid, [rows[i].uid for i in ids if i in rows])
        self.playlistsChanged.emit()
        self._refresh("library")
        self.tell(f"{count(len(ids), 'song')} of {len(files):,} found")
        return pid

    # ------------------------------------------------------------------ small things
    def tell(self, text: str):
        self._toast.setText(text)
        self._toast.adjustSize()
        self._toast.setFixedWidth(min(self._toast.sizeHint().width(), max(200, self.width() - 40)))
        self._toast.move((self.width() - self._toast.width()) // 2, max(10, self.height() - 150))
        self._toast.show()
        self._toast.raise_()
        self._toast_timer.start()
        access.announce(self, text)
        self.told.emit(text)

    def show_file(self, path: str):
        try:
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        except OSError:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))

    def filter_help(self):
        d = QDialog(self.window())
        d.setWindowTitle("Filters")
        t = QPlainTextEdit(FILTER_HELP)
        t.setReadOnly(True)
        t.setFont(font(13, mono=True))
        t.setMinimumSize(560, 470)
        l = QVBoxLayout(d)
        l.addWidget(t)
        b = QDialogButtonBox(QDialogButtonBox.Close)
        b.rejected.connect(d.reject)
        l.addWidget(b)
        d.exec()

    def properties(self, r):
        d = QDialog(self.window())
        d.setWindowTitle("Properties")
        d.setMinimumWidth(560)
        f = QFormLayout()
        w = self.lib.wave(r.path, r.sub)
        at = (f"{r.movement_no} of {r.movements}" if r.movements else str(r.movement_no)) if r.movement_no else ""
        movement = f"{r.movement} ({at})" if r.movement and at else r.movement or at
        people = {}
        for role, name in (self.lib.credits(r.id) if r.id else []):
            if role not in ("composer", "lyricist", "conductor"):
                people.setdefault(db.role_name(role), []).append(name)
        for k, v in (("Title", r.title), ("Artist", r.artist), ("Album", r.album), ("Album artist", r.album_artist), ("Genre", r.genre), ("Composer", r.composer),
                     ("Work", r.work or ""), ("Movement", movement), ("Conductor", r.conductor or ""), ("Lyricist", r.lyricist or ""),
                     *((role, ", ".join(names)) for role, names in list(people.items())[:12]), ("Year", r.year or ""), ("Track", f"{r.track} of {r.tracks}" if r.track and r.tracks else r.track or ""), ("Disc", r.disc or ""),
                     ("Length", clock(r.duration)), ("Format", r.format), ("Bit rate", f"{r.bitrate / 1000:,.0f} kbit/s" if r.bitrate else ""), ("Channels", r.channels or ""), ("ReplayGain", f"{r.gain:+.2f} dB" if r.gain is not None else ""),
                     ("Loudness", f"{w[1]:.1f} LUFS" if w and w[1] is not None else ""), ("Played", f"{r.plays or 0} times"), ("Part of the file", f"{clock(r.begin)} to {clock(r.finish) if r.finish else 'the end'}" if r.sub else ""), ("File", r.path), ("Note", r.error or "")):
            if v != "":
                e = QLineEdit(str(v))
                e.setReadOnly(True)
                e.setFrame(False)
                e.setCursorPosition(0)
                f.addRow(k + ":", e)
        l = QVBoxLayout(d)
        l.addLayout(f)
        b = QDialogButtonBox(QDialogButtonBox.Close)
        b.rejected.connect(d.reject)
        l.addWidget(b)
        d.exec()

    def sound_menu(self, w: QWidget):
        m = QMenu(self)
        self.fill_sound(m)
        s = m.sizeHint()
        at = w.mapToGlobal(QPoint(0, 0))
        m.popup(QPoint(at.x(), at.y() - s.height() - 4) if at.y() - s.height() > 20 else w.mapToGlobal(QPoint(0, w.height())))

    def fill_sound(self, m: QMenu):
        pl = self.player

        def choice(title, items, value, use):
            s = m.addMenu(title)
            g = QActionGroup(s)
            for v, t in items:
                a = s.addAction(t)
                a.setCheckable(True)
                a.setChecked(v == value)
                a.setActionGroup(g)
                a.triggered.connect(lambda _=False, v=v: use(v))
            return s
        from .fxpanel import fill_menu
        e = m.addMenu("Enhancements")
        fill_menu(e, self)
        m.addAction("Equalizer…", self.equalizerRequested.emit)
        own = pl.filters.get(pl.output)
        f = m.addMenu("Parametric filters")
        f.addAction("Load a file… (AutoEq, Equalizer APO, REW)", self.load_filters)
        if own:
            f.addAction(f"Remove “{own['name']}”".replace("&", "&&"), lambda: pl.set_filters("", ""))
        choice("Even volume", [("off", "Off"), ("auto", "By itself"), ("song", "Song by song"), ("album", "Album by album")], pl.level, lambda v: pl.set("level", v))
        lv = choice("Volume level", [(k, f"{TARGET_NAMES[k]} ({v:.0f} LUFS)".replace("-", "−")) for k, v in TARGETS.items()], pl.target, lambda v: pl.set("target", v))
        lv.setEnabled(pl.level != "off")
        m.addSeparator()
        devs = engine.devices()
        outs = [("", "Windows' usual device")] + [(d.id, d.name) for d in devs] + [("asio:" + n, f"ASIO: {d}") for n, d in engine.asio_drivers()]
        choice("Output", outs, pl.output if any(v == pl.output for v, _ in outs) else "", lambda v: pl.set("output", v))
        a = m.addAction("Exclusive: past Windows' mixer")
        a.setCheckable(True)
        a.setChecked(pl.exclusive)
        a.setEnabled(not pl.asio)
        a.setToolTip("Other programs are silent meanwhile")
        a.triggered.connect(lambda on: pl.set("exclusive", on))
        d = pl.driver(ask=False) if pl.asio else None       # only what the driver has said already: a menu doesn't load it
        if d is not None:
            pairs = [((i, i + 1), f"{d.outputs[i]} + {d.outputs[i + 1]}") for i in range(0, len(d.outputs) - 1, 2)]
            pairs += [((i, i), f"{d.outputs[i]} alone (both mixed)") for i in range(len(d.outputs))][:0 if len(d.outputs) > 1 else 1]
            choice("ASIO outputs", pairs, (pl.asio_left, pl.asio_right), lambda v: (pl.set("asio_left", v[0]), pl.set("asio_right", v[1])))
            choice("ASIO buffer", [(0, f"The driver's choice ({d.preferred} frames)")] + [(f, f"{f} frames") for f in d.sizes()],
                   pl.asio_buffer, lambda v: pl.set("asio_buffer", v))
        a = m.addAction("The device takes each song's rate")
        a.setCheckable(True)
        a.setChecked(pl.follow)
        a.setToolTip("Exclusive and ASIO: the device changes to the song's rate; off, songs are converted to its own")
        a.triggered.connect(lambda on: pl.set("follow", on))
        m.addSeparator()
        a = m.addAction("Peak guard")
        a.setCheckable(True)
        a.setChecked(pl.guard)
        a.setToolTip("Keeps peaks under -0.5 dBFS; off, what goes over is clipped, and counted")
        a.triggered.connect(lambda on: pl.set("guard", on))
        choice("Dither", [("none", "None"), ("tpdf", "TPDF"), ("shaped", "Shaped (TPDF, the noise away from 1-6 kHz)")], pl.dither, lambda v: pl.set("dither", v))
        choice("Converter", [("quick", "FFmpeg's own"), ("good", "soxr, 20 bits"), ("best", "soxr, 28 bits"), ("finest", "soxr, 33 bits")],
               pl.converter, lambda v: pl.set("converter", v))
        mon = m.addMenu("Monitor")
        mon.addAction("Monitor section…", self.show_monitor)
        mon.addSeparator()
        a = mon.addAction(f"Dim {pl.dim_db:.0f} dB")
        a.setCheckable(True)
        a.setChecked(pl.dimmed)
        a.triggered.connect(pl.set_dim)
        g = QActionGroup(mon)
        for key, text in (("stereo", "Stereo"), ("mono", "Mono (the middle alone)"), ("sides", "The sides alone"), ("left", "Left alone"), ("right", "Right alone")):
            a = mon.addAction(text)
            a.setCheckable(True)
            a.setChecked(pl.monitor["mode"] == key)
            a.setActionGroup(g)
            a.triggered.connect(lambda _=False, key=key: pl.set_monitor(mode=key))
        mon.addSeparator()
        for key, text in (("swap", "Left and right exchanged"), ("flip_left", "The left turned over"), ("flip_right", "The right turned over")):
            a = mon.addAction(text)
            a.setCheckable(True)
            a.setChecked(pl.monitor[key])
            a.triggered.connect(lambda on, key=key: pl.set_monitor(**{key: on}))
        if pl.cal_db is not None:
            mon.addSeparator()
            mon.addAction(f"Reference level ({pl.cal_db:.1f} dB)", pl.to_reference)
        m.addSeparator()
        choice("Crossfeed for headphones", [(0.0, "Off"), (.3, "A little"), (.6, "Medium"), (1.0, "Strong")], pl.crossfeed, lambda v: pl.set("crossfeed", v))
        choice("Songs overlap", [(0.0, "Off")] + [(float(s), f"{s} seconds") for s in (2, 4, 6, 8, 12)], pl.crossfade, lambda v: pl.set("crossfade", v))
        am = m.addMenu("AutoMix")
        a = am.addAction("Songs into each other on the beat")
        a.setCheckable(True)
        a.setChecked(pl.automix)
        a.triggered.connect(lambda on: pl.set("automix", on))
        am.addSeparator()
        g = QActionGroup(am)
        for beats in automix.LENGTHS:
            a = am.addAction(f"Over {beats // 4} bars")
            a.setCheckable(True)
            a.setChecked(pl.automix_beats == beats)
            a.setActionGroup(g)
            a.triggered.connect(lambda _=False, v=beats: pl.set("automix_beats", v))
        am.addSeparator()
        g = QActionGroup(am)
        for pc in automix.STRETCHES:
            a = am.addAction("Tempo as it is" if not pc else f"Tempo changed by up to {pc} %")
            a.setCheckable(True)
            a.setChecked(pl.automix_stretch == pc)
            a.setActionGroup(g)
            a.triggered.connect(lambda _=False, v=pc: pl.set("automix_stretch", v))
        k = choice("Karaoke", [(v, t) for v, t in KARAOKE_NAMES.items()], pl.karaoke, lambda v: pl.set("karaoke", v))
        k.addSeparator()
        g = QActionGroup(k)
        for v, t in KARAOKE_LO_NAMES.items():
            a = k.addAction(t)
            a.setCheckable(True)
            a.setChecked(pl.karaoke_lo == v)
            a.setActionGroup(g)
            a.triggered.connect(lambda _=False, v=v: pl.set("karaoke_lo", v))
        choice("Balance", [(x / 10, "Middle" if not x else f"{abs(x) * 10} % to the {'right' if x > 0 else 'left'}") for x in (-10, -6, -3, 0, 3, 6, 10)], pl.balance, lambda v: pl.set("balance", v))
        choice("Channels", [(0, "Stereo"), (1, "Mono"), (2, "Left and right exchanged")], pl.mono, lambda v: pl.set("mono", v))
        choice("Speed", [(x, f"{x:g}x") for x in (.5, .75, .9, 1.0, 1.1, 1.25, 1.5, 2.0)], pl.speed, lambda v: pl.set_tempo(v, pl.pitch))
        choice("Pitch", [(x, "As it is" if not x else f"{x:+d} semitones") for x in (-6, -4, -3, -2, -1, 0, 1, 2, 3, 4, 6)], pl.pitch, lambda v: pl.set_tempo(pl.speed, v))
        m.addSeparator()
        a = m.addAction("Stop after this song")
        a.setCheckable(True)
        a.setChecked(pl.stop_after)
        a.triggered.connect(pl.set_stop_after)
        self.fill_sleep(m.addMenu("Sleep timer" + (f" ({self.sleep_words()})" if self.sleep_words() else "")))

    def fill_sleep(self, m: QMenu):
        g = QActionGroup(m)
        now = -1 if self.player.stop_after else self.sleep.mode
        for v, t in SLEEP_TIMES:
            a = m.addAction(t)
            a.setCheckable(True)
            a.setChecked(now == v)
            a.setActionGroup(g)
            a.triggered.connect(lambda _=False, v=v: self.set_sleep(v))

    def load_filters(self):
        f, _ = QFileDialog.getOpenFileName(self.window(), "Parametric filters", "", "Filters (*.txt)")
        if f:
            try:
                with open(f, "rb") as h:
                    text = tags.decode(h.read(1 << 18))
            except OSError as e:
                self.tell(f"Couldn't be read: {e.strerror or e}")
                return
            n = self.player.set_filters(os.path.splitext(os.path.basename(f))[0], text)
            self.tell(f"{count(n, 'filter')} for this output" if n else "There are no filters in this file.")

    def fill_looks(self, m: QMenu):
        g = QActionGroup(m)
        for i, t in enumerate(LOOKS):
            a = QAction(t, m)
            a.setCheckable(True)
            a.setChecked(i == self.look)
            a.setActionGroup(g)
            a.triggered.connect(lambda _=False, i=i: self.set_look(i))
            m.addAction(a)
        s = m.addMenu("Now playing")
        g2 = QActionGroup(s)
        for i, t in ((-1, "As the look"), (0, "Library"), (1, "Studio"), (2, "Stage")):
            a = s.addAction(t)
            a.setCheckable(True)
            a.setChecked(i == self._now_fixed)
            a.setActionGroup(g2)
            a.triggered.connect(lambda _=False, i=i: self.fix_now(i))

    def title(self) -> str:
        r = self.player.now()
        return f"{r.title}, {r.artist}" if r is not None and r.artist else r.title if r is not None else ""

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._toast.move((self.width() - self._toast.width()) // 2, max(10, self.height() - 150))
        if self.zip_strip is not None and self.zip_strip.isVisible():
            self.zip_strip.place()


class QueuePanel(slidepanel.SlidePanel):
    def __init__(self, page: MusicPage):
        super().__init__(page, "musicQueue", 380)
        self.page = page
        theme.styled(self, lambda: f"QFrame#musicQueue {{ background: {theme.PANEL}; border-left: 1px solid {theme.BORDER}; }}")
        self.title = QLabel("Queue")
        self.title.setFont(font(16, QFont.DemiBold))
        self.info = QLabel("")
        self.info.setProperty("dim", True)
        close = button("close", "Close (Q)", 32, 12)
        close.clicked.connect(self.close_panel)
        clear, save = QPushButton("Clear"), QPushButton("Save as playlist…")
        clear.clicked.connect(page.player.clear)
        save.clicked.connect(lambda: page.player.queue.items and page.new_playlist([r.uid for r in page.player.queue.items], page.player.source))
        h = QHBoxLayout()
        h.addWidget(self.title)
        h.addWidget(self.info)
        h.addStretch(1)
        h.addWidget(close)
        b = QHBoxLayout()
        b.addWidget(save)
        b.addStretch(1)
        b.addWidget(clear)
        self.list = MiniQueue(page)
        l = QVBoxLayout(self)
        l.setContentsMargins(14, 12, 10, 12)
        l.setSpacing(8)
        l.addLayout(h)
        l.addWidget(self.list, 1)
        l.addLayout(b)
        page.player.queueChanged.connect(self._count)
        page.player.songChanged.connect(self._count)
        access.make_keyboard(self)

    def on_open(self):
        self._count()
        self.list.refresh()
        self.list.center()

    def _count(self):
        items = self.page.player.queue.items
        left = sum(r.duration or 0 for r in items[max(0, self.page.player.queue.at):])
        self.info.setText(f"{count(len(items), 'song')}, {long_time(left)} to go" if items else "empty")


SLEEP_TIMES = ((0, "Off"), (15, "15 minutes"), (30, "30 minutes"), (45, "45 minutes"), (60, "1 hour"), (90, "1½ hours"),
               (-1, "At the end of this song or chapter"))


class FoldersDialog(QDialog):
    def __init__(self, page: MusicPage):
        super().__init__(page.window())
        self.page = page
        self.setWindowTitle("Where to look for music")
        self.setMinimumSize(580, 420)
        self.chk = QCheckBox("This whole PC (every internal and USB drive)")
        self.chk.setChecked(page.whole_pc)
        hint = QLabel("Every sound, in hidden folders too. What has no album, belongs to a program or game and names no artist gets a "
                      "section of its own, Sounds. " + db.short_rule(page.lib.least))
        self.chk_programs = QCheckBox("Leave out programs, games, hidden folders and Windows")
        self.chk_programs.setChecked(page.leave_out)
        self.chk_programs.setEnabled(page.whole_pc)
        self.chk.toggled.connect(self.chk_programs.setEnabled)
        self.list = QListWidget()
        self.list.setAccessibleName("Folders of music")
        self.list.addItems(page.folders)
        add, rem = QPushButton("Add…"), QPushButton("Remove")
        add.clicked.connect(self._add)
        rem.clicked.connect(lambda: self.list.takeItem(self.list.currentRow()))
        for x in (add, rem):
            x.setAutoDefault(False)
        note = QLabel("Looking for music only reads files. They're changed only when you save in the tag editor, never moved or uploaded.")
        for x in (hint, note):
            x.setWordWrap(True)
            x.setProperty("dim", True)
        b = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        b.accepted.connect(self._ok)
        b.rejected.connect(self.reject)
        h = QHBoxLayout()
        h.addWidget(add)
        h.addWidget(rem)
        h.addStretch(1)
        l = QVBoxLayout(self)
        l.setSpacing(10)
        l.addWidget(self.chk)
        l.addWidget(hint)
        l.addWidget(self.chk_programs)
        l.addWidget(QLabel("Folders of music (with everything inside them):"))
        l.addWidget(self.list, 1)
        l.addLayout(h)
        l.addWidget(note)
        l.addWidget(b)

    def _add(self):
        d = QFileDialog.getExistingDirectory(self, "Folder with music")
        if d:
            self.list.addItem(os.path.normpath(d))

    def _ok(self):
        folders = [self.list.item(i).text() for i in range(self.list.count())]
        p = self.page
        self.accept()
        if (folders, self.chk.isChecked(), self.chk_programs.isChecked()) != (p.folders, p.whole_pc, p.leave_out):
            p.set_sources(folders, self.chk.isChecked(), self.chk_programs.isChecked())


class MiniMusic(QWidget):
    """A small window above the others."""
    closed = Signal()

    def __init__(self, page: MusicPage):
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.page, pl = page, page.player
        self.setWindowTitle(paths.APP_NAME)
        self.setWindowIcon(QApplication.windowIcon())
        self.setFixedSize(400, 124)
        self.cover = CoverView(page.covers, 100, 5)
        self.title, self.artist = Elided("", 14, QFont.DemiBold), Elided("", 12.5, QFont.Normal, "TEXT_DIM")
        self.seek = Seek(False, 16)
        self.seek.sought.connect(pl.seek)
        self.prev, self.playb, self.nextb = button("prev", "Previous song", 34, 14), button("play", "Play", 38, 16, round_=True), button("next", "Next song", 34, 14)
        self.prev.clicked.connect(pl.previous)
        self.playb.clicked.connect(pl.toggle)
        self.nextb.clicked.connect(pl.next)
        self.t = QLabel("")
        self.t.setFont(font(11, mono=True))
        self.t.setProperty("dim", True)
        self.back = button("fullscreen", "Back to the window (W)", 30, 13)
        self.back.clicked.connect(self.closed)
        b = QHBoxLayout()
        b.setSpacing(4)
        for x in (self.prev, self.playb, self.nextb):
            b.addWidget(x)
        b.addSpacing(6)
        b.addWidget(self.t)
        b.addStretch(1)
        b.addWidget(self.back)
        v = QVBoxLayout()
        v.setSpacing(2)
        v.addWidget(self.title)
        v.addWidget(self.artist)
        v.addWidget(self.seek)
        v.addLayout(b)
        l = QHBoxLayout(self)
        l.setContentsMargins(12, 12, 12, 10)
        l.setSpacing(12)
        l.addWidget(self.cover, 0, Qt.AlignTop)
        l.addLayout(v, 1)
        self._drag = None
        pl.songChanged.connect(self.refresh)
        pl.stateChanged.connect(self.refresh)
        pl.positionChanged.connect(self._pos)
        access.make_keyboard(self)
        self.refresh()

    def place(self):
        x, y = page_pos = (self.page.qs.value("music/mini_x", -1, type=int), self.page.qs.value("music/mini_y", -1, type=int))
        s = next((s for s in QApplication.screens() if s.availableGeometry().contains(QRect(x, y, self.width(), self.height()).center())), None)
        if s is None or page_pos == (-1, -1):
            g = (self.page.window().screen() or QApplication.primaryScreen()).availableGeometry()
            x, y = g.right() - self.width() - 20, g.bottom() - self.height() - 20
        self.move(x, y)

    def refresh(self):
        pl, r = self.page.player, self.page.player.now()
        self.cover.set(r.cover if r else "", (r.album or r.title) if r else "", r.artist if r else "")
        self.title.setText(r.title if r else "Nothing plays")
        self.artist.setText(r.artist if r else "")
        self.seek.set_song(pl.duration, b"")
        theme.set_button_icon(self.playb, "pause" if pl.playing and not pl.paused else "play")
        self._pos(pl.pos)

    def _pos(self, t):
        if self.isVisible():
            self.seek.set_pos(t)
            self.t.setText(f"{clock(t)} / {clock(self.page.player.duration)}")

    def showEvent(self, e):
        self.refresh()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.PANEL))
        p.setPen(QColor(theme.BORDER))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):
        if self._drag is not None:
            self._drag = None
            self.page.qs.setValue("music/mini_x", self.x())
            self.page.qs.setValue("music/mini_y", self.y())

    def mouseDoubleClickEvent(self, e):
        self.closed.emit()

    def wheelEvent(self, e):
        self.page.player.set_volume(self.page.player.volume + (.03 if e.angleDelta().y() > 0 else -.03))

    def keyPressEvent(self, e):
        pl = self.page.player
        k = e.key()
        if k in (Qt.Key_Escape, Qt.Key_W):
            self.closed.emit()
        elif k in (Qt.Key_Space, Qt.Key_K):
            pl.toggle()
        elif k in (Qt.Key_Right, Qt.Key_Left):
            pl.jump(5 if k == Qt.Key_Right else -5)
        elif k in (Qt.Key_PageDown, Qt.Key_PageUp):
            pl.next() if k == Qt.Key_PageDown else pl.previous()
        else:
            super().keyPressEvent(e)

    def closeEvent(self, e):
        self.closed.emit()
        super().closeEvent(e)


__all__ = ["MusicPage", "MiniMusic", "LEVELS", "QSize"]
