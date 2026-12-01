"""The Music tab: the library's folders and scans, what the looks ask for, now playing, the queue, playlists, the small window."""
from __future__ import annotations

import json
import os
import random
import subprocess
import threading
import time

from PySide6.QtCore import QPoint, QRect, QSettings, QSize, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QDesktopServices, QFont, QPainter
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QMenu,
                               QMessageBox, QPlainTextEdit, QPushButton, QStackedWidget, QVBoxLayout, QWidget)

from .. import access, media, paths, slidepanel, theme
from ..corner import FULL, WINDOW, CornerButton
from . import db, engine, scan, tags
from .analysis import Analyzer
from .covers import Covers
from .looks import Browse, LibraryLook, MiniQueue, StageLook, StudioLook
from .player import LEVELS, MusicPlayer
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
    _scanned = Signal(int, object)
    _opened = Signal(int, object, bool)

    def __init__(self, qs: QSettings, eq, hide_after=lambda: 2.0, parent=None):
        super().__init__(parent)
        self.qs, self._hide_after = qs, hide_after
        data = paths.data_dir()
        self.lib = db.Library(str(data / "music.db"))
        self.covers = Covers(str(data / "music-covers"), self)
        self.player = MusicPlayer(self.lib, qs, eq, self)
        self.browse = Browse(qs, self.lib)
        self.analyzer = Analyzer(self)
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
        self.stack = QStackedWidget()
        o = QVBoxLayout(self)
        o.setContentsMargins(0, 0, 0, 0)
        o.addWidget(self.stack)
        self.qpanel: QueuePanel | None = None
        self.fxpanel = None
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
        self.analyzer.ready.connect(self._on_wave)
        self.covers.colorFound.connect(self._on_color)
        self._scanned.connect(self._on_scan)
        self._opened.connect(self._on_opened)
        self._changes = QTimer(self, singleShot=True, interval=900, timeout=lambda: self._refresh("library"))
        self._seen_timer = QTimer(self, singleShot=True, interval=SCAN_SEEN, timeout=self._scan_takes_long)
        pl.restore()

    def hide_after(self) -> float:
        return self._hide_after()

    def shutdown(self):
        self._stop_scan()
        self._seen_timer.stop()
        self._toast_timer.stop()
        self._changes.stop()
        if self.mini is not None:
            self.mini.hide()
        self.player.shutdown()
        self.analyzer.shutdown()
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
    def play(self, rows, at: int = 0, source: str = ""):
        self.player.play(rows, at, source or self.browse.title())

    def play_album(self, album: int):
        rows = self.lib.album_songs(album)
        if rows:
            self.play(rows, 0, rows[0].album)

    def play_shuffled(self, rows):
        rows = list(rows)
        if not self.player.queue.shuffle:
            random.shuffle(rows)
            self.play(rows, 0)
        else:
            self.play(rows, random.randrange(len(rows)))

    def shuffle_ids(self, ids, title: str):
        if ids:
            ids = random.sample(ids, min(len(ids), 2000))
            got = self.lib.rows(ids)
            self.player.play([got[i] for i in ids if i in got], 0, title)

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
        if r is not None:
            w = self.lib.wave(r.path, r.sub)
            if w and w[0]:
                self.wave = w[0]
                if r.lufs is None and w[1] is not None:
                    r.lufs, r.true_peak = w[1], w[2]
            elif self.player.playing:
                self.analyzer.want(r)
            nxt = self.player.queue.following()
            if self.player.playing and nxt >= 0:
                n = self.player.queue.items[nxt]
                if not self.lib.wave(n.path, n.sub):
                    self.analyzer.want(n, False)
        self.player.waveChanged.emit()
        self.stateChanged.emit()

    def _on_wave(self, path, sub, data, lufs, peak):
        if data is None:
            return
        try:
            self.lib.set_wave(path, sub, 0.0, data, lufs, peak)
        except Exception:
            pass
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
        if play:
            self.player.play(rows, 0, os.path.basename(os.path.dirname(rows[0].path)))
        else:
            self.player.add(rows)
            self.tell(f"{count(len(rows), 'song')} added to the queue")

    @staticmethod
    def _row(s: tags.Song) -> db.Row:
        v = {k: None for k in db.Row.__slots__}
        v.update(id=0, path=s.path, sub=0, title=s.title, artist=s.artist, album_id=0, disc=s.disc, track=s.track, duration=s.duration, begin=0.0, finish=0.0, codec=s.codec, rate=s.rate,
                 bits=s.bits, channels=s.channels, bitrate=s.bitrate, lossless=int(s.codec in tags.LOSSLESS), year=s.year, genre="; ".join(s.genres), composer=s.composer, gain=s.gain,
                 peak=s.peak, album_gain=s.album_gain, album_peak=s.album_peak, bpm=s.bpm, mkey=s.key, rating=s.rating, fav=0, plays=0, last=0, added=0, lyrics=int(bool(s.lyrics)),
                 work=s.work, movement=s.movement, conductor=s.conductor, error=s.error, album=s.album, album_artist=s.albumartist, cover="", color="")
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

    def set_sources(self, folders: list[str], whole_pc: bool, leave: bool):
        """Where to look. What's no longer covered leaves the library; its ratings are kept."""
        self.set_folders(folders)
        self.qs.setValue("music/whole_pc", whole_pc)
        self.qs.setValue("music/leave", leave)
        self.qs.setValue("music/last_full", 0)
        self.rescan()
        if not self.folders and not whole_pc:
            for (p,) in self.lib.db.execute("SELECT DISTINCT path FROM songs").fetchall():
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
               "whole": self.whole_pc, "leave": self.leave_out, "light": light}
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
        m.addAction("Open in File Explorer", lambda: os.startfile(path) if os.path.isdir(path) else self.tell("This folder isn't there now."))
        key = os.path.normcase(os.path.normpath(path))
        own = [f for f in self.folders if os.path.normcase(os.path.normpath(f)) == key]
        if own:
            m.addAction("Stop looking in this folder", lambda: self.set_sources([f for f in self.folders if f not in own], self.whole_pc, self.leave_out))
        elif not any((key + "\\").startswith(os.path.normcase(os.path.normpath(f)).rstrip("\\") + "\\") for f in self.folders):
            m.addAction("All of it is music", lambda: self.set_sources(self.folders + [path], self.whole_pc, self.leave_out)).setToolTip("Its short sounds become songs, too")
        m.popup(at)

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
        for k, v in (("Title", r.title), ("Artist", r.artist), ("Album", r.album), ("Album artist", r.album_artist), ("Genre", r.genre), ("Composer", r.composer), ("Year", r.year or ""), ("Track", r.track or ""), ("Disc", r.disc or ""),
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
        choice("Loudness", [("off", "As it is"), ("auto", "Alike, by itself"), ("song", "Alike, song by song"), ("album", "Alike, album by album")], pl.level, lambda v: pl.set("level", v))
        m.addSeparator()
        devs = engine.devices()
        choice("Output", [("", "Windows' usual device")] + [(d.id, d.name) for d in devs], pl.output if any(d.id == pl.output for d in devs) else "", lambda v: pl.set("output", v))
        a = m.addAction("Exclusive: past Windows' mixer")
        a.setCheckable(True)
        a.setChecked(pl.exclusive)
        a.setToolTip("Other programs are silent meanwhile")
        a.triggered.connect(lambda on: pl.set("exclusive", on))
        m.addSeparator()
        choice("Crossfeed for headphones", [(0.0, "Off"), (.3, "A little"), (.6, "Medium"), (1.0, "Strong")], pl.crossfeed, lambda v: pl.set("crossfeed", v))
        choice("Songs overlap", [(0.0, "Off")] + [(float(s), f"{s} seconds") for s in (2, 4, 6, 8, 12)], pl.crossfade, lambda v: pl.set("crossfade", v))
        choice("Balance", [(x / 10, "Middle" if not x else f"{abs(x) * 10} % to the {'right' if x > 0 else 'left'}") for x in (-10, -6, -3, 0, 3, 6, 10)], pl.balance, lambda v: pl.set("balance", v))
        choice("Channels", [(0, "Stereo"), (1, "Mono"), (2, "Left and right exchanged")], pl.mono, lambda v: pl.set("mono", v))
        choice("Speed", [(x, f"{x:g}x") for x in (.5, .75, .9, 1.0, 1.1, 1.25, 1.5, 2.0)], pl.speed, lambda v: pl.set_tempo(v, pl.pitch))
        choice("Pitch", [(x, "As it is" if not x else f"{x:+d} semitones") for x in (-6, -4, -3, -2, -1, 0, 1, 2, 3, 4, 6)], pl.pitch, lambda v: pl.set_tempo(pl.speed, v))
        m.addSeparator()
        a = m.addAction("Stop after this song")
        a.setCheckable(True)
        a.setChecked(pl.stop_after)
        a.triggered.connect(pl.set_stop_after)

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


class QueuePanel(slidepanel.SlidePanel):
    def __init__(self, page: MusicPage):
        super().__init__(page, "musicQueue", 380)
        self.page = page
        self.setStyleSheet(f"QFrame#musicQueue {{ background: {theme.PANEL}; border-left: 1px solid {theme.BORDER}; }}")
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


class FoldersDialog(QDialog):
    def __init__(self, page: MusicPage):
        super().__init__(page.window())
        self.page = page
        self.setWindowTitle("Where to look for music")
        self.setMinimumSize(580, 420)
        self.chk = QCheckBox("This whole PC (every internal and USB drive)")
        self.chk.setChecked(page.whole_pc)
        hint = QLabel("Every sound, in hidden folders too. What has no album and is shorter than 30 seconds, or belongs to a program or game "
                      "and names no artist, gets a section of its own, Sounds.")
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
        note = QLabel("Files are only read, never changed, moved or uploaded.")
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
        self.title, self.artist = Elided("", 14, QFont.DemiBold), Elided("", 12.5, QFont.Normal, theme.TEXT_DIM)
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
