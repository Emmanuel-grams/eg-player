"""Main window: player + Resolve-style mini editor (media pool, inspector, timeline, deliver)."""
from __future__ import annotations

import copy
import os
import re
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QEvent, QLocale, QObject, QPoint, QPointF, QProcess, QRectF, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QCursor, QHoverEvent, QKeyEvent, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QDialog, QFileDialog, QInputDialog, QLabel, QMainWindow,
                               QMenu, QMessageBox, QPlainTextEdit, QSizePolicy, QSplitter, QStackedWidget, QTabBar,
                               QToolButton, QToolTip, QVBoxLayout, QWidget)

import time

from . import access, backup, captions, discs, fileassoc, fullscreen, motion, paths, power, saver, sources, taskbar, theme, titlebar, tray, updater
from .access import Access, Speaker
from .backup_dialog import RestoreDialog
from .browser import MediaBrowser, length_text
from .captions_dialog import CaptionsDialog, mb
from .comfort import Dimmer, QueueStore, SkipButton, Skipper, SleepTimer, StillCard, StillWatching
from .equalizer import Equalizer, EqualizerDialog
from .enhance import Applier, CropFinder, Enhance
from .enhance_panel import EnhancePanel
from .export_dialog import ExportDialog
from .default_dialog import DefaultPlayerDialog
from .update_dialog import UpdateDialog, update_source
from .library import THUMB_WIDTH
from .lists import Lists
from .mediakeys import PAUSED, PLAYING, MediaControls
from .media import MediaInfo, MediaManager, thumbnail_file
from .movie import MovieControls, TracksPanel
from .mpvwidget import MpvWidget
from .panels import Inspector, MediaPool
from .playqueue import PlayQueue, QueuePanel
from .positions import Positions, norm
from .corner import FULL, SAVER, SETTINGS, WINDOW, CornerButton, FilmCorner, MenuButton
from .saver import SaverControl
from .segments import SegmentFinder, from_chapters
from .project import Clip, History, Timeline, fmt_timecode, frame_of, load_project, save_project
from .timeline import TimelinePanel
from .transport import SPEED_PRESETS, TransportBar
from .upnext import UpNext

SHORTCUTS = """\
MEDIA BROWSER
  Ctrl+1 / 2 / 3       Media browser / player / music
  Enter, double-click  Play the selected video
  Ctrl+F               Search      F5  rescan      Ctrl+wheel  thumbnail size
  Hover a thumbnail    Preview; move along it to look through the video
  Ctrl+Shift+F / W     Favourite / watch list (also while a video plays)
  Ctrl+Shift+L         Open a web link
  Shift+S              Screen saver (anywhere; any key ends it)
  Ctrl+,               Settings      Ctrl+U  accessibility settings
  F11                  Full screen / window (anywhere)      Esc  leave it

PLAYBACK
  Space / K            Play / pause
  ← / →                Previous / next frame (hold to repeat)
  Shift+← / →          Back / forward 1 second
  Ctrl+← / →           Back / forward 5 seconds
  Right-drag on video  Jog frame by frame
  Mouse wheel on bar   Step frames
  J / L                Shuttle reverse / forward (press again: 2×, 4×, 8×)
  Home / End           Start / end
  Page Up / Down       Previous / next video in the list or folder
  [ / ]                Speed −10 % / +10 %
  Ctrl+[ / Ctrl+]      Speed −1 % / +1 %
  \\                    Speed back to 100 %
  M                    Mute      ↑ / ↓  volume (player) or edit points (timeline)
  I / O                Mark In / Out      Alt+I / Alt+O clear
  Ctrl+L               Loop In→Out

MOVIE MODE AND QUEUE
  T                    Movie mode      Esc  leave it      F  full screen / window
  ← / →  in movie mode Back / forward 10 seconds      wheel, ↑ / ↓  volume
  Tab / Shift+Tab      Through the controls      Space, Enter  press one
  Q / E                Queue / enhancements      W  mini player
  0 … 9                Jump to 0 … 90 % (movie mode)      J / L  10 seconds back / forward
  , / .                One frame back / forward      S  skip intro or credits
  Shift+N / Shift+P    Next / previous video

MUSIC
  Space / K            Play / pause      Shift+N / P  next / previous song
  Ctrl+← / →           Back / forward 5 seconds      Ctrl+↑ / ↓  volume      M  mute
  T                    Now playing       Ctrl+L  lyrics      Q  queue      E  enhancements      W  mini player
  Ctrl+Shift+A         Analyzer: spectrum, spectrogram, phase, levels
  Ctrl+Shift+C         Compare versions (1 to 4 switch), notes (N), loops (L), blind test
  Ctrl+Shift+X         Export as you hear it, or to a loudness target; check files for faults
  Ctrl+Shift+R         Processors: each with its real settings, curves to drag, undo (Ctrl+Z), chains
  Ctrl+Shift+M         Monitor section: the level in dB, calibrated; mono, the sides, one side alone
  Ctrl+Shift+H         Shuffle on / off; right-click a shuffle button for every song, chosen albums, artists, genres, folders…
  Ctrl+Shift+J         Surprise me: a song from anywhere on this PC, played now
  Ctrl+Shift+D         Dim the music, and back
  Ctrl+Shift+Y         Listening diary: a day, week, month or year; the year in review (kept on this PC only)
  Ctrl+Shift+T         Edit tags: one song or thousands, from file names, find and replace; every change can be undone
  Ctrl+Alt+1 / 2 / 3   Library, Studio, Stage        F  full screen
  Ctrl+F               Search      F5  look for new music      Alt+←  back
  Enter                Open an album, play a song        Ctrl+Enter  play the album

SUBTITLES AND AUDIO TRACKS
  C                    Subtitles on / off
  Ctrl+Shift+U / A     Next subtitle / audio track
  G / H                Subtitles 0.1 s earlier / later      Shift+G / H  sound

ACCESSIBILITY
  Shift+E              Equalizer
  Ctrl+U               Accessibility settings: size, contrast, captions, spoken help …
  F6 / Shift+F6        Next / previous part of the window
  Tab / Shift+Tab      Next / previous control      Space, Enter  press      arrows  move a slider
  Queue                Enter plays      Delete removes      Alt+↑ / Alt+↓ moves

DETAIL VIEWING
  Mouse wheel          Zoom at cursor (Ctrl = fine)
  Left-drag            Pan when zoomed      Middle-click  Fit
  + / -                Zoom in / out
  0 / 1 / 2 / 4 / 8    Fit / 100 % / 200 % / 400 % / 800 %
  P                    Pixel Peep: nearest-neighbour, pixel grid, RGB read-out
  Ctrl+I               Media info overlay
  Ctrl+Shift+S         Save the current frame as a lossless PNG
  F / double-click     Fullscreen      Esc  leave fullscreen

EDITOR (Ctrl+E)
  Tab                  Viewer shows Source / Timeline
  F12 / F9             Append / insert In→Out to timeline
  B or Ctrl+B          Split clip at playhead (razor)
  Delete               Delete selected clip (ripple)
  Ctrl+D               Duplicate clip
  Ctrl+Z / Ctrl+Y      Undo / redo
  Drag clip / edges    Move clip / trim (ripple)
  Ctrl+wheel           Zoom timeline      Shift+Z  fit timeline
  Ctrl+M               Export timeline    Ctrl+Shift+E  export source In→Out
  Ctrl+S               Save project
"""


class _Menus:
    """The menus, kept for ☰ (they used to make a menu bar): built with addMenu, as a menu bar's would be."""

    def __init__(self, owner: QWidget):
        self.owner, self.menus = owner, []

    def addMenu(self, title: str) -> QMenu:
        m = QMenu(title, self.owner)
        self.menus.append(m)
        return m


class MenuKeys(QObject):
    """With the menus behind ☰, the keys a menu bar answers to: Alt by itself opens them, Alt and a menu's letter opens that
    menu (Alt+F: File), and so does F10."""

    def __init__(self, window):
        super().__init__(window)
        self.w = window
        self.armed = False
        QApplication.instance().installEventFilter(self)

    def _here(self, o) -> bool:
        w = self.w
        return (isinstance(o, QWidget) and o.window() is w and w.isActiveWindow() and QApplication.activePopupWidget() is None
                and w.tabs.btn_menu.isVisible())

    def eventFilter(self, o, e):
        t = e.type()
        if t == QEvent.KeyPress:
            k, mods = e.key(), e.modifiers()
            if k == Qt.Key_Alt:
                if not e.isAutoRepeat():     # Qt leaves Alt itself out of the modifiers of Alt's own press
                    self.armed = mods in (Qt.NoModifier, Qt.AltModifier) and self._here(o)
                return False
            self.armed = False
            if mods == Qt.AltModifier and Qt.Key_A <= k <= Qt.Key_Z and chr(k).lower() in self.w.menu_letters and self._here(o):
                self.w.show_main_menu(True, chr(k).lower())
                return True
            if k == Qt.Key_F10 and mods == Qt.NoModifier and self._here(o):
                self.w.show_main_menu(True)
                return True
        elif t == QEvent.KeyRelease and e.key() == Qt.Key_Alt:
            go, self.armed = self.armed and self._here(o), False
            if go:
                self.w.show_main_menu(True)
                return True
        elif t in (QEvent.MouseButtonPress, QEvent.Wheel, QEvent.WindowDeactivate):
            self.armed = False
        return False


def _natural_key(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


class PageTabs(QTabBar):
    """The pages, after ☰ (every menu); at the right end, buttons for the screen saver and full screen, and on the Music page the
    switch between its looks. The line under the current page slides to the next one. In place of Windows' title bar
    (titlebar.Chrome), Lyrelight's name comes first and the window buttons have room kept for them at the right end; the
    empty parts of the row move the window (drag_at)."""

    MENU = 46       # room for ☰: the style sheet leaves this much (and the name's) before the first tab
    NAME_PAD, NAME_GAP = 16, 6      # the name: from the window's edge, and to ☰'s room

    def __init__(self):
        super().__init__()
        self.lead = self.MENU       # before the first tab: ☰, and the name when it shows
        self.caps = 0               # at the right end: the window buttons' room
        self.name = QLabel(paths.APP_NAME, self)
        self.name.setObjectName("appName")
        self.name.hide()
        self.btn_menu = MenuButton()
        self.btn_menu.setParent(self)
        self.btn_settings, self.btn_saver, self.btn_full = CornerButton(SETTINGS), CornerButton(SAVER), CornerButton(FULL)
        for b in (self.btn_settings, self.btn_saver, self.btn_full):
            b.setParent(self)
        self._seen = -1
        self._from = self._to = QRectF()
        self._mark = motion.Value(self, self.update, 1.0)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place()

    def showEvent(self, e):
        super().showEvent(e)
        self.updateGeometry()       # the tabs know their size only now, after the window's layout has asked
        self._place()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() in (QEvent.StyleChange, QEvent.FontChange):     # the style sheet sizes the tabs: the layout asks again
            self.updateGeometry()
            self._place()

    def event(self, e):
        t = e.type()
        if t in (QEvent.HoverEnter, QEvent.HoverMove) and e.position().x() < self.lead:     # by ☰: no tab lights up
            away = QPointF(-1, -1)
            return super().event(QHoverEvent(QEvent.HoverMove, away, away, away))
        if t == QEvent.ToolTip and e.pos().x() < self.lead:
            QToolTip.hideText()
            return True
        return super().event(e)

    def mousePressEvent(self, e):
        if e.position().x() < self.lead:      # beside ☰, not on the first tab
            e.ignore()
            return
        super().mousePressEvent(e)

    # ---- the line under the current page
    def _line(self, i: int) -> QRectF:
        if not 0 <= i < self.count():
            return QRectF()
        r = self.tabRect(i)
        thick = 3 if theme.HIGH else 2
        left = r.left() + (self.lead if i == 0 else 1)
        return QRectF(left, r.top() + r.height() - thick, r.left() + r.width() - 1 - left, thick)

    def paintEvent(self, e):
        super().paintEvent(e)
        i = self.currentIndex()
        if i < 0:
            return
        if i != self._seen:         # moved on (by a click, a key or the program): from where the line was
            was = self._painted() if self._seen >= 0 else QRectF()
            self._seen = i
            self._from, self._to = was, self._line(i)
            if was.isNull() or not self.isVisible():
                self._mark.jump(1.0)
            else:
                self._mark.jump(0.0)
                self._mark.to(1.0, motion.NORMAL, motion.MOVE)
        elif not self._mark.moving:
            self._from, self._to = QRectF(), self._line(i)      # the tabs may have moved meanwhile
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.ACCENT))
        r = self._painted()
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)

    def _painted(self) -> QRectF:
        a, b, k = self._from, self._to, self._mark.value
        if a.isNull() or b.isNull():
            return b
        return QRectF(a.x() + (b.x() - a.x()) * k, b.y(), a.width() + (b.width() - a.width()) * k, b.height())

    def set_room(self, caps: int, name: bool):
        """Room for the window buttons at the right end, and the name before ☰ (in place of Windows' title bar)"""
        if caps == self.caps and name == self.name.isVisibleTo(self):
            return
        self.caps = caps
        self.name.setVisible(name)
        self.name.adjustSize()
        lead = self.MENU + (self.NAME_PAD + self.name.width() + self.NAME_GAP if name else 0)
        if lead != self.lead:
            self.lead = lead
            self.setStyleSheet(f"QTabBar#pageTabs::tab:first {{ margin-left: {lead}px; }}" if lead != self.MENU else "")
        self.updateGeometry()
        self._place()

    def drag_at(self, p: QPoint) -> bool:
        """Whether a point of the row moves the window: nothing there to click (the name is no button)"""
        c = self.childAt(p)
        if c is not None and c is not self.name:
            return False
        i = self.tabAt(p)
        return i < 0 or (i == 0 and p.x() < self.lead)

    def _place(self):
        self.name.adjustSize()
        self.name.move(self.NAME_PAD, (self.height() - self.name.height()) // 2)
        m = self.btn_menu
        m.resize(m.sizeHint())
        m.move(self.lead - self.MENU + (self.MENU - m.width()) // 2, (self.height() - m.height()) // 2)
        used = self.tabRect(self.count() - 1).right() if self.count() else 0
        room = self.width() - used - 20 - self.caps
        s = self.switch
        if s is not None:
            s.adjustSize()
        looks = s.width() + 14 if s is not None and self.looks else 0
        all_ = (self.btn_settings, self.btn_saver, self.btn_full)
        for b in all_:
            b.set_small(False)
        words = sum(b.sizeHint().width() for b in all_) + 20
        for b in all_:      # without the words if there's no room for them
            b.set_small(words + looks > room)
        x = self.width() - 8 - self.caps
        for b in (self.btn_full, self.btn_saver, self.btn_settings):
            b.resize(b.sizeHint())
            x -= b.width()
            b.move(x, (self.height() - b.height()) // 2)
            b.setVisible(x > used + 8)
            x -= 6
        if s is not None:
            s.move(x - s.width() - 8, (self.height() - s.height()) // 2)
            s.setVisible(self.looks and s.x() > used + 12)

    def set_full(self, on: bool):
        self.btn_full.set(WINDOW if on else FULL)
        self._place()

    switch = None      # between the looks of the Music page
    looks = False

    def show_looks(self, on: bool):
        self.looks = on
        self._place()


class MainWindow(QMainWindow):
    _discReady = Signal(int, str, str)  # which search, the disc's name, what's wrong

    def __init__(self, files: list[str] | None = None):
        super().__init__()
        self.qs = QSettings(paths.APP_ID, paths.APP_ID)
        self.access = Access(self.qs, self)
        self.scale = access.wanted_scale(self.qs)  # what the program was started with
        theme.set_look(QApplication.instance(), theme.look_wanted(self.qs), self.access.high_contrast)
        self.setWindowTitle(paths.APP_NAME)
        self.resize(1440, 900)
        self.setAcceptDrops(True)

        self.media = MediaManager(self)
        self.tl = Timeline()
        self.history = History(self.tl)
        self.project_path: str | None = None
        self.dirty = False

        self.mode = "source"
        self.source_path = ""
        self.source_resume: tuple[str, float] | None = None
        self.marks: dict[str, list] = {}
        self.cur_seg = -1
        self.global_speed = 1.0
        self.shuttle = 1.0
        self.reverse = False
        self.base_volume = float(self.qs.value("volume", 100.0, type=float))
        self.show_frames = bool(self.qs.value("show_frames", False, type=bool))
        self.loop_on = False
        self.info_on = False
        self._resume_after_scrub = False
        self._reverse_from = 0.0
        self._fs_restore = None
        self._edl_path = paths.temp_dir() / "timeline.edl"
        self.positions = Positions(paths.data_dir() / "positions.json")
        self._loaded = ""               # the file whose position the viewer is reporting
        self._resume_note = ""
        self.playlist: list[str] = []      # what "next video" goes through; empty: the folder
        self._pending_subs: list[str] = []
        self.captions = captions.CaptionManager(self)
        self._caption_progress = 0.0

        # ---------------------------------------------------------------- widgets
        self.viewer = MpvWidget(hwdec=self.qs.value("hwdec", "auto-safe"),
                                quality=self.qs.value("quality", "high"))
        self.viewer.click_to_pause = bool(self.qs.value("click_to_pause", True, type=bool))
        self.viewer.setAccessibleName("Video")
        self.playq = PlayQueue(self)
        self.movie = MovieControls(self.viewer)
        self.tracks = TracksPanel(self.viewer)
        self.qpanel = QueuePanel(self.playq, self.viewer)
        self.upnext = UpNext(self.viewer)
        self.enh = Enhance(self.qs, self)
        self.eq = Equalizer(self.qs, self)
        self._eq_dialog: EqualizerDialog | None = None
        self.applier = Applier(self.viewer, self.enh, self.access, self.eq, self)
        self.epanel = EnhancePanel(self.enh, self.access, self.viewer)
        self.speaker = Speaker(self)
        self.single_keys = access.SingleKeys()
        self._watcher = access.Watcher(self.access, self)
        self._settings_dialog = None     # made when it's first wanted
        self.crops = CropFinder(self)
        self.segfinder = SegmentFinder(self)
        self.skipper = Skipper(self)
        self.film_corner = FilmCorner(self.viewer)
        self.skip_button = SkipButton(self.viewer)
        self.stay_button = SkipButton(self.viewer)
        self.still_card = StillCard(self.viewer)
        self.still = StillWatching()
        self._still_next = ""
        self.sleep = SleepTimer(self)
        from .music.alarm import AlarmClock
        self.alarms = AlarmClock(self.qs, self)          # rings with the music page, made then if it isn't yet
        self.alarms.ring.connect(lambda a: self.music.ring(a))
        self._sleep_gain = 1.0
        self.dimmer = Dimmer(self)
        self.qstore = QueueStore()
        self.lists = Lists(paths.data_dir() / "lists.json", self)
        self._queue_timer = QTimer(self, singleShot=True, interval=1500, timeout=self._save_queue)
        self._smart_subs: tuple | None = None     # (until which position, sid before, visibility before)
        self._movie_restore = (False, False, False)
        self._after_black = ""
        self._around_key = None
        self._around_has = (False, False)
        self.media_keys = MediaControls(self)
        self.taskbar = taskbar.Taskbar(self, self.qs)       # buttons under the preview, progress, the right-click list
        self._media_timer = QTimer(self, singleShot=True, interval=120, timeout=self._now_changed)
        self._media_tick = QTimer(self, interval=5000, timeout=self._media_update)
        self._taskbar_tick = QTimer(self, interval=1000, timeout=self._taskbar_update)
        self._media_shown: tuple = ()
        self._steps = 0                 # videos to go on or back, not done yet
        self._step_timer = QTimer(self, singleShot=True, interval=180, timeout=self._do_steps)
        self._place_timer = QTimer(self, singleShot=True, interval=400, timeout=self.positions.save)
        self._broken = ""               # the video that couldn't be opened
        self._disc_token = 0
        self._disc_then = None
        self._disc_movie = False
        self._good_discs: set[str] = set()  # looked at and tried, so far
        self._closing = False
        self.transport = TransportBar()
        self.pool = MediaPool()
        self.inspector = Inspector()
        self.tlpanel = TimelinePanel(self.tl, self.media)
        self.tlv = self.tlpanel.view
        self.pool.setMinimumWidth(190)
        self.inspector.setMinimumWidth(270)

        viewer_box = QWidget()
        vb = QVBoxLayout(viewer_box)
        vb.setContentsMargins(0, 0, 0, 0)
        vb.setSpacing(0)
        vb.addWidget(self.viewer, 1)
        vb.addWidget(self.transport)
        self.top_split = QSplitter(Qt.Horizontal)
        self.top_split.addWidget(self.pool)
        self.top_split.addWidget(viewer_box)
        self.top_split.addWidget(self.inspector)
        self.top_split.setStretchFactor(0, 0)
        self.top_split.setStretchFactor(1, 1)
        self.top_split.setStretchFactor(2, 0)
        self.top_split.setSizes([300, 900, 300])
        self.top_split.setCollapsible(1, False)
        self.main_split = QSplitter(Qt.Vertical)
        self.main_split.addWidget(self.top_split)
        self.main_split.addWidget(self.tlpanel)
        self.main_split.setStretchFactor(0, 1)
        self.main_split.setStretchFactor(1, 0)
        self.main_split.setSizes([620, 260])
        self.main_split.setCollapsible(0, False)

        # ---- pages: media browser | player
        self.browser = MediaBrowser(self.qs, self.positions, self.playq, self.lists)
        self.tabs = PageTabs()
        self.tabs.setObjectName("pageTabs")
        self.tabs.setAccessibleName("Pages")
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(False)
        self.tabs.setFocusPolicy(Qt.NoFocus)
        self.tabs.setIconSize(QSize(15, 15))
        self.tabs.addTab(theme.glyph_icon("library"), "Media browser")
        self.tabs.addTab(theme.glyph_icon("video"), "Player")
        self.tabs.addTab(theme.glyph_icon("note"), "Music")
        self.tabs.setTabToolTip(0, "All your videos (Ctrl+1)")
        self.tabs.setTabToolTip(2, "Your music (Ctrl+3)")
        self.tabs.setTabToolTip(1, "Player and editor (Ctrl+2)")
        self.pages = motion.pages(QStackedWidget(), 14)
        self.pages.addWidget(self.browser)
        self.pages.addWidget(self.main_split)
        self._music = None                 # the Music page, as soon as it's needed
        self._music_holder = QWidget()
        QVBoxLayout(self._music_holder).setContentsMargins(0, 0, 0, 0)
        self.pages.addWidget(self._music_holder)
        self._music_waits = False          # paused by a video; goes on when the page is shown again
        self._music_first = False          # music has played last, not a video: the media keys are for it
        self._music_full: bool | None = None
        self._resume_on_return = False
        central = QWidget()
        cl = QVBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(self.tabs)
        cl.addWidget(self.pages, 1)
        self.setCentralWidget(central)
        self._borderless = fullscreen.Borderless(self, cl)
        self._mini = fullscreen.Mini(self)
        self._mini_was_full = False
        self.chrome = titlebar.Chrome(self, self.tabs, self.qs, self._window_state,    # the row in place of the title bar
                                      menu_opens=lambda: setattr(self.menu_keys, "armed", False))

        self.lbl_media = QLabel("")
        self.lbl_media.setProperty("dim", True)
        self.statusBar().addPermanentWidget(self.lbl_media)
        self.btn_captions = QToolButton()
        self.btn_captions.setObjectName("captionBadge")
        self.btn_captions.setFocusPolicy(Qt.NoFocus)
        self.btn_captions.setCursor(Qt.PointingHandCursor)
        self.btn_captions.setPopupMode(QToolButton.InstantPopup)
        cm = QMenu(self.btn_captions)
        cm.addAction("Stop creating captions", self.captions.stop)
        self.btn_captions.setMenu(cm)
        self.btn_captions.hide()
        self.statusBar().addPermanentWidget(self.btn_captions)
        self.btn_update = QToolButton()
        self.btn_update.setFocusPolicy(Qt.NoFocus)
        self.btn_update.setCursor(Qt.PointingHandCursor)
        self._set_update_badge(None)
        self.btn_update.clicked.connect(self._on_update_badge)
        self.statusBar().addPermanentWidget(self.btn_update)
        self.statusBar().setSizeGripEnabled(False)
        self._update_info = None
        self._update_dialog = None
        self._default_dialog = None
        self._updating = False
        self._auto_checker = updater.CheckWorker(self)
        self._auto_checker.finished.connect(self._on_auto_check)

        self._commit_timer = QTimer(self, singleShot=True, interval=500,
                                    timeout=lambda: self._commit("Adjust clip", reload=False))
        self._reload_timer = QTimer(self, singleShot=True, interval=60, timeout=self._reload_timeline)
        self._fs_timer = QTimer(self, interval=150, timeout=self._fs_autohide)
        self._fs_pos, self._fs_moved = QPoint(), 0.0
        self._fs_hidden_from: QPoint | None = None
        self._pointer = QCursor.pos
        self._info_timer = QTimer(self, interval=500, timeout=self._refresh_info)
        self._pos_timer = QTimer(self, interval=5000, timeout=self._save_position)
        self._pos_timer.start()
        self._pos_disk = time.monotonic()

        self.saver = SaverControl(self, self.qs, self._saver_state, lambda: self.movie._last_move if self.movie.active else 0.0,
                                  self._saver_picture, self._saver_watched, lambda on: self._saver_fill() if on else self._saver_unfill(),
                                  self._saver_stage)
        self._slept = False  # the sleep timer has stopped the film
        self._saver_paused: tuple | None = None  # the film that waits for the screen saver to end
        self._saver_soon = QTimer(self, singleShot=True, interval=120, timeout=self._saver_now)  # a menu or a button has gone by then
        self._build_actions()
        self.menu_keys = MenuKeys(self)
        self._connect()
        self.chrome.refresh()       # before the size is restored: it's measured without Windows' title bar
        self._restore_ui()
        self.applier.apply_general()
        access.make_keyboard(self)
        self._apply_access()
        QApplication.styleHints().colorSchemeChanged.connect(self._on_colour_scheme)    # Windows' light or dark, for Same as Windows
        if self.enh["remember_queue"]:
            kept = [f for f in self.qstore.load() if sources.there(f)]
            if kept:
                self.playq.add(kept)
        self._apply_audio()
        self.transport.set_volume(self.base_volume)
        self._update_title_badge()

        # started on its own: the media browser. Started with a file: straight to the player.
        self.show_browser()
        self.open_given(files or [])
        # the notification area: closing may keep it there (it quits by itself only when the window closes for good)
        QApplication.setQuitOnLastWindowClosed(False)
        self.tray = tray.Tray(self)
        self._tray_keys()
        self.tray.listen(files or [])         # what another start is given plays here: Lyrelight is one
        self.taskbar.recent_changed()         # the list as it is now, a moment after starting
        QTimer.singleShot(4000, self._auto_update_check)

    def open_given(self, files: list[str]):
        """Files Lyrelight was started with, or given by another start (tray.py: Lyrelight is one)"""
        for f in files:
            if os.path.isfile(f) and f.lower().endswith(".egproj"):
                self.open_project(f)
                break
        media_files = [f for f in files if sources.is_link(f) or (os.path.exists(f) and not f.lower().endswith(".egproj"))]
        if media_files:
            self._disc_movie = self.act_movie_always.isChecked()
            if self.open_any(media_files) and self.act_movie_always.isChecked():
                QTimer.singleShot(0, self.enter_movie)

    # ================================================================ the notification area
    def _tray_keys(self):
        """Alt+F4 does what × does: with the window kept in the notification area, it's no longer File → Exit's"""
        keep = self.tray.close_to_tray() and self.tray.available()
        self.act_exit.setShortcuts([] if keep else [QKeySequence("Alt+F4")])

    def _leave_for_tray(self):
        """Before the window hides in the notification area: no full screen, movie mode, screen saver or shaded monitors left"""
        self.saver.end(True)
        if self.movie.active:
            self.leave_movie()
        self._saver_unfill()
        if self._music_full is not None:
            maxed, self._music_full = self._music_full, None
            self._exit_full(maxed)
        elif self.isFullScreen():
            self._leave_full()

    def _asks_before_closing(self) -> bool:
        run = self.captions.running
        return (run is not None and not run.auto) or bool(self.dirty and self.tl.clips)

    # ================================================================ setup
    def _act(self, text, slot, shortcut=None, checkable=False, menu: QMenu | None = None, tip=None):
        a = QAction(text, self)
        if shortcut:
            seqs = shortcut if isinstance(shortcut, (list, tuple)) else [shortcut]
            a.setShortcuts([QKeySequence(s) for s in seqs])
            a.setShortcutContext(Qt.WindowShortcut)
        a.setCheckable(checkable)
        if tip:
            a.setStatusTip(tip)
        a.triggered.connect(slot)
        a.triggered.connect(lambda: self.still.reset())
        self.addAction(a)
        if menu is not None:
            menu.addAction(a)
        return a

    def _build_actions(self):
        mb = _Menus(self)
        self._chosen: dict[str, dict] = {"on_top": {}, "full": {}, "quality": {}, "hwdec": {}, "theme": {}}   # menu choices, kept in step
        # ---- File
        m = mb.addMenu("&File")
        self._act("&Open video…", self.open_dialog, "Ctrl+O", menu=m)
        self._act("Open &web link…", self.open_link, "Ctrl+Shift+L", menu=m)
        self.disc_menu = m.addMenu("Open &disc")
        self.disc_menu.aboutToShow.connect(self._fill_disc_menu)
        self._fill_disc_menu()
        self.recent_menu = m.addMenu("Open &recent")
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        self._act("Add to the &queue…", self.queue_dialog, menu=m)
        self._act("&Import media to pool…", self.import_dialog, "Ctrl+Shift+I", menu=m)
        m.addSeparator()
        self._act("&New project", self.new_project, "Ctrl+N", menu=m)
        self._act("Open &project…", self.open_project_dialog, "Ctrl+Shift+O", menu=m)
        self._act("&Save project", self.save_project, "Ctrl+S", menu=m)
        self._act("Save project &as…", lambda: self.save_project(ask=True), menu=m)
        m.addSeparator()
        self._act("&Export timeline…", self.export_timeline, "Ctrl+M", menu=m)
        self._act("Export source In→&Out…", self.export_source, "Ctrl+Shift+E", menu=m)
        self._act("Save &frame as PNG", self.snapshot, "Ctrl+Shift+S", menu=m)
        m.addSeparator()
        self.act_exit = self._act("E&xit", self.close, "Alt+F4", menu=m)   # always quits; × and Alt+F4 may keep it in the notification area

        # ---- Edit
        m = mb.addMenu("&Edit")
        self._act("&Undo", self.undo, "Ctrl+Z", menu=m)
        self._act("&Redo", self.redo, ["Ctrl+Y", "Ctrl+Shift+Z"], menu=m)
        m.addSeparator()
        self._act("&Split at playhead", self.split, ["B", "Ctrl+B"], menu=m)
        self._act("&Delete clip (ripple)", self.delete_clip, ["Del", "Backspace"], menu=m)
        self._act("D&uplicate clip", self.duplicate_clip, "Ctrl+D", menu=m)
        m.addSeparator()
        self._act("&Append In→Out to timeline", self.append_source, "F12", menu=m)
        self._act("&Insert In→Out at playhead", self.insert_source, "F9", menu=m)
        m.addSeparator()
        self._act("&Fit timeline", self.tlv.zoom_fit, "Shift+Z", menu=m)
        self._act("Zoom timeline in", lambda: self.tlv.zoom(1.5), "Ctrl+=", menu=m)
        self._act("Zoom timeline out", lambda: self.tlv.zoom(1 / 1.5), "Ctrl+-", menu=m)

        # ---- Playback
        m = mb.addMenu("&Playback")
        self._act("&Play / Pause", self.toggle_play, ["Space", "K"], menu=m)
        self._act("&Next frame", lambda: self._arrow(1), "Right", menu=m)
        self._act("Pre&vious frame", lambda: self._arrow(-1), "Left", menu=m)
        self._act("Forward 1 s", lambda: self.jump(1.0), "Shift+Right", menu=m)
        self._act("Back 1 s", lambda: self.jump(-1.0), "Shift+Left", menu=m)
        self._act("Forward 5 s", lambda: self.jump(5.0), "Ctrl+Right", menu=m)
        self._act("Back 5 s", lambda: self.jump(-5.0), "Ctrl+Left", menu=m)
        self._act("Shuttle forward", lambda: self._movie_skip(self.movie.skip) if self.movie.active else self.shuttle_forward(),
                  "L", menu=m)
        self._act("Shuttle reverse", lambda: self._movie_skip(-self.movie.skip) if self.movie.active else self.shuttle_reverse(),
                  "J", menu=m)
        self._act("One frame back", lambda: self.step(-1), ",")
        self._act("One frame forward", lambda: self.step(1), ".")
        self._act("Skip intro or credits", lambda: self.skipper.skip_now(self.viewer.duration), "S", menu=m)
        self._act("Go to start", self.go_start, "Home", menu=m)
        self._act("Go to end", self.go_end, "End", menu=m)
        self._act("Up (volume / previous edit)", lambda: self.up_down(-1), "Up")
        self._act("Down (volume / next edit)", lambda: self.up_down(1), "Down")
        m.addSeparator()
        sm = m.addMenu("&Speed")
        self._act("Faster (+10 %)", lambda: self.nudge_speed(10), "]", menu=sm)
        self._act("Slower (−10 %)", lambda: self.nudge_speed(-10), "[", menu=sm)
        self._act("Faster (+1 %)", lambda: self.nudge_speed(1), "Ctrl+]", menu=sm)
        self._act("Slower (−1 %)", lambda: self.nudge_speed(-1), "Ctrl+[", menu=sm)
        self._act("Reset to 100 %", lambda: self.transport.speed.setValue(100), "\\", menu=sm)
        sm.addSeparator()
        for pct in SPEED_PRESETS:
            a = sm.addAction(f"{pct:g} %")
            a.triggered.connect(lambda _=False, v=pct: self.transport.speed.setValue(v))
        self._act("Custom speed…", self._focus_speed, "Ctrl+Shift+P", menu=sm)
        self.act_pitch = self._act("Keep audio pitch at any speed", self._toggle_pitch, checkable=True, menu=m)
        self.act_pitch.setChecked(True)
        m.addSeparator()
        self._act("Mark &In", self.mark_in, "I", menu=m)
        self._act("Mark &Out", self.mark_out, "O", menu=m)
        self._act("Clear In", lambda: self._set_mark(0, None), "Alt+I", menu=m)
        self._act("Clear Out", lambda: self._set_mark(1, None), "Alt+O", menu=m)
        self.act_loop = self._act("&Loop In→Out", self._toggle_loop_action, "Ctrl+L", checkable=True, menu=m)
        m.addSeparator()
        self._act("Previous video", lambda: self.step_video(-1), ["PgUp", "Shift+P"], menu=m)
        self._act("Next video", lambda: self.step_video(1), ["PgDown", "Shift+N"], menu=m)
        self.act_autoplay = self._act("Play the next video automatically", self._toggle_autoplay, checkable=True, menu=m)
        self.act_autoplay.setChecked(bool(self.qs.value("autoplay", True, type=bool)))
        m.addSeparator()
        self.act_resume = self._act("Continue videos where they were stopped", self._toggle_resume, checkable=True, menu=m)
        self.act_resume.setChecked(bool(self.qs.value("resume", True, type=bool)))
        self._act("Forget where videos were stopped", self._forget_positions, menu=m)
        m.addSeparator()
        self.act_fav = self._act("&Favourite", lambda: self._toggle_list("favourites"), "Ctrl+Shift+F", checkable=True, menu=m)
        self.act_later = self._act("On the &watch list", lambda: self._toggle_list("later"), "Ctrl+Shift+W", checkable=True, menu=m)
        self.titles_menu = m.addMenu("&Titles on the disc")
        self.titles_menu.aboutToShow.connect(self._fill_titles)
        self.titles_menu.menuAction().setVisible(False)
        m.aboutToShow.connect(self._sync_lists)
        m.addSeparator()
        self._act("&Mute", lambda: self.viewer.set_mute(not self.viewer.muted), "M", menu=m)

        # ---- Audio / Subtitles (filled when opened, with the video's own tracks)
        self.m_audio = mb.addMenu("&Audio")
        self.m_audio.aboutToShow.connect(self._fill_audio_menu)
        self.act_aid = self._act("Next audio track", lambda: self._cycle("aid"), "Ctrl+Shift+A")
        self.act_eq = self._act("E&qualizer…", self.show_equalizer, "Shift+E")
        self.act_adelay = [self._act("Sound 0.1 s earlier", lambda: self._shift("audio-delay", -0.1), "Shift+G"),
                           self._act("Sound 0.1 s later", lambda: self._shift("audio-delay", 0.1), "Shift+H")]
        self.m_subs = mb.addMenu("&Subtitles")
        self.m_subs.aboutToShow.connect(self._fill_subs_menu)
        self.act_subs = self._act("Subtitles on / off", self.toggle_subs, "C")
        self.act_sid = self._act("Next subtitle track", lambda: self._cycle("sid"), "Ctrl+Shift+U")
        self.act_sdelay = [self._act("Subtitles 0.1 s earlier", lambda: self._shift("sub-delay", -0.1), "G"),
                           self._act("Subtitles 0.1 s later", lambda: self._shift("sub-delay", 0.1), "H")]
        self.act_caption_style = self._act("Caption st&yle…", lambda: self.show_access("Captions"))
        self.act_load_subs = self._act("&Load a subtitle file…", self.load_subtitles)
        self.act_make_caps = self._act("&Create captions…", self.create_captions)
        self.act_auto_caps = self._act("Create captions by itself for videos without subtitles", self._toggle_auto_captions,
                                       checkable=True)
        self.act_save_caps = self._act("&Save the captions as…", self.save_captions)
        self._fill_audio_menu()
        self._fill_subs_menu()

        # ---- View
        m = mb.addMenu("&View")
        self._act("&Media browser", self.show_browser, "Ctrl+1", menu=m)
        self._act("P&layer", self.show_player, "Ctrl+2", menu=m)
        self._act("M&usic", self.show_music, "Ctrl+3", menu=m)
        m.addSeparator()
        self.act_movie = self._act("Mo&vie mode", self.toggle_movie, "T", checkable=True, menu=m)
        self.act_movie_always = self._act("Open videos in movie mode", self._toggle_movie_always, checkable=True, menu=m)
        self.act_movie_always.setChecked(bool(self.qs.value("movie/always", False, type=bool)))
        self.browser.btn_movie.setChecked(self.act_movie_always.isChecked())
        self._act("Show the &queue", self._movie_queue, "Q", menu=m)
        self._act("E&nhancements…", self._movie_enhance, "E", menu=m)
        self._act("Mini pla&yer", self.toggle_mini, "W", menu=m)
        m.addSeparator()
        self.act_editor = self._act("&Editor (media pool, inspector, timeline)", self.toggle_editor, "Ctrl+E",
                                    checkable=True, menu=m)
        self._act("Viewer: Source / &Timeline", self._tab, "Tab", menu=m)
        self._act("&Fullscreen", self.full_screen, ["F11", "Alt+Return"], menu=m)
        self._act("Film in full screen", self.toggle_fullscreen, "F")
        self._act("Leave fullscreen", self.leave_fullscreen, "Esc")
        self.act_leave = self._act("Back to the window", self._browser_escape, "Esc")
        self.act_leave.setEnabled(False)
        m.addSeparator()
        self._act("Zoom in", lambda: self.viewer.zoom_by(1.25), ["+", "="], menu=m)
        self._act("Zoom out", lambda: self.viewer.zoom_by(0.8), "-", menu=m)
        self._act("Fit to window", lambda: self._digit(0), "0", menu=m)
        for key, pct in (("1", 100), ("2", 200), ("4", 400), ("8", 800)):
            self._act(f"Zoom {pct} %", lambda _=False, k=int(key): self._digit(k), key, menu=m)
        for key in "35679":
            self._act(f"Jump to {key}0 %", lambda _=False, k=int(key): self._digit(k), key)
        self.act_peep = self._act("&Pixel Peep (nearest-neighbour + grid + RGB)", self._toggle_peep_action, "P",
                                  checkable=True, menu=m)
        self.act_grid = self._act("Show pixel grid in Pixel Peep", self._toggle_grid, checkable=True, menu=m)
        self.act_grid.setChecked(True)
        self.act_info = self._act("Media &info overlay", self._toggle_info_action, "Ctrl+I", checkable=True, menu=m)
        m.addSeparator()
        om = m.addMenu("Keep on &top")
        g_top = QActionGroup(self)
        for key, label in (("off", "Off"), ("playing", "While a video plays"), ("always", "Always")):
            a = om.addAction(label)
            self._chosen["on_top"][key] = a
            a.setCheckable(True)
            a.setChecked(self.qs.value("view/on_top", "off") == key)
            a.triggered.connect(lambda _=False, k=key: self._set_on_top(k))
            g_top.addAction(a)
        lm = m.addMenu("T&heme")
        g_look = QActionGroup(self)
        for key, label in theme.LOOKS:
            a = lm.addAction(label)
            self._chosen["theme"][key] = a
            a.setCheckable(True)
            a.setChecked(theme.wanted(self.qs) == key)
            a.triggered.connect(lambda _=False, k=key: self.set_theme(k))
            g_look.addAction(a)
        self._act("Screen saver &now", self.toggle_saver, "Shift+S", menu=m)
        sv = m.addMenu("&Screen saver")
        sv.aboutToShow.connect(lambda: self._fill_saver_menu(sv))
        si = m.addMenu("Start&up intro")
        si.aboutToShow.connect(lambda: self._fill_intro_menu(si))
        fm = m.addMenu("F&ull screen type")
        g0 = QActionGroup(self)
        kind = self._fullscreen_kind()
        for key, label in ((fullscreen.BORDERLESS, "Borderless (recommended)"),
                           (fullscreen.EXCLUSIVE, "Exclusive (the monitor may go black for a moment)")):
            a = fm.addAction(label)
            self._chosen["full"][key] = a
            a.setCheckable(True)
            a.setChecked(kind == key)
            a.triggered.connect(lambda _=False, k=key: self._set_fullscreen_kind(k))
            g0.addAction(a)
        qm = m.addMenu("Rendering &quality")
        g = QActionGroup(self)
        for key, label in (("high", "High (EWA Lanczos sharp — best detail)"), ("balanced", "Balanced (Spline36)"),
                           ("fast", "Fast (bilinear — weak GPUs)")):
            a = qm.addAction(label)
            self._chosen["quality"][key] = a
            a.setCheckable(True)
            a.setChecked(self.viewer.quality == key)
            a.triggered.connect(lambda _=False, k=key: self._set_quality(k))
            g.addAction(a)
        hm = m.addMenu("&Hardware decoding")
        g2 = QActionGroup(self)
        cur = self.qs.value("hwdec", "auto-safe")
        for key, label in (("auto-safe", "Auto (GPU, recommended)"), ("auto-copy-safe", "Auto copy-back"),
                           ("no", "Off (software decoding)")):
            a = hm.addAction(label)
            self._chosen["hwdec"][key] = a
            a.setCheckable(True)
            a.setChecked(cur == key)
            a.triggered.connect(lambda _=False, k=key: self._set_hwdec(k))
            g2.addAction(a)
        self.act_click = self._act("Click video to play/pause", self._toggle_click, checkable=True, menu=m)
        self.act_click.setChecked(self.viewer.click_to_pause)
        self.act_frames = self._act("Show frame numbers", self.toggle_time_format, checkable=True, menu=m)
        self.act_frames.setChecked(self.show_frames)

        # ---- Tools / Help
        m = mb.addMenu("&Tools")
        self._act("&Settings…", lambda: self.show_settings(), "Ctrl+,", menu=m)
        self.act_access = self._act("&Accessibility…", lambda: self.show_access(), "Ctrl+U", menu=m)
        self._act("Next part of the window", lambda: self._next_area(1), "F6")
        self._act("Previous part of the window", lambda: self._next_area(-1), "Shift+F6")
        m.addSeparator()
        if updater.installed_dir() is None:  # the installer already registers "Open with"
            self._act("Add \"Open with Lyrelight\" to Explorer", self.register_assoc, menu=m)
            self._act("Remove Explorer integration", self.unregister_assoc, menu=m)
            m.addSeparator()
        else:
            self._act("Make Lyrelight the &default player…", self.show_default_dialog, menu=m)
            m.addSeparator()
        self._act("&Back up settings…", self.back_up, menu=m)
        self._act("&Restore settings…", self.restore, menu=m)
        m.addSeparator()
        self._act("Open snapshot folder", lambda: os.startfile(self._snapshot_dir()), menu=m)
        self._act("Clear thumbnail / waveform cache", self._clear_cache, menu=m)
        self._act("Remove speech models…", self._remove_models, menu=m)
        # ---- Music
        m = mb.addMenu("&Music")
        self.m_music = m
        u = lambda f: (lambda *_: f(self.music))
        first = len(self.actions())
        self._act("Play / pause music", u(lambda p: p.player.toggle()), ["Space", "K"], menu=m)
        self._act("Next song", u(lambda p: p.player.next()), "Shift+N", menu=m)
        self._act("Previous song", u(lambda p: p.player.previous()), "Shift+P", menu=m)
        self._act("5 seconds on", u(lambda p: p.player.jump(5)), "Ctrl+Right")
        self._act("5 seconds back", u(lambda p: p.player.jump(-5)), "Ctrl+Left")
        self._act("Music louder", u(lambda p: p.player.set_volume(p.player.volume + .05)), "Ctrl+Up")
        self._act("Music quieter", u(lambda p: p.player.set_volume(p.player.volume - .05)), "Ctrl+Down")
        self._act("Music silent", u(lambda p: p.player.set_muted(not p.player.muted)), "M")
        m.addSeparator()
        self._act("Now playing", u(lambda p: p.toggle_now()), "T", menu=m)
        self._act("Lyrics", u(lambda p: p.toggle_lyrics()), "Ctrl+L", menu=m)
        self._act("Queue", u(lambda p: p.toggle_queue()), "Q", menu=m)
        self._act("Sound enhancements", u(lambda p: p.toggle_fx()), "E", menu=m)
        self._act("Processors (engineer's view)", u(lambda p: p.show_processors()), "Ctrl+Shift+R", menu=m)
        self._act("Analyzer", u(lambda p: p.show_analyzer()), "Ctrl+Shift+A", menu=m)
        self._act("Compare and take notes", u(lambda p: p.show_compare()), "Ctrl+Shift+C", menu=m)
        self._act("Export as you hear it…", u(lambda p: p.show_deliver()), "Ctrl+Shift+X", menu=m)
        self._act("Monitor section", u(lambda p: p.show_monitor()), "Ctrl+Shift+M", menu=m)
        self._act("Listening diary", u(lambda p: p.show_diary()), "Ctrl+Shift+Y", menu=m)
        self._act("Dim the music", u(lambda p: p.player.set_dim(not p.player.dimmed)), "Ctrl+Shift+D")
        self._act("Check files for faults…", u(lambda p: p.show_deliver(check=True)), menu=m)
        self._act("Edit tags…", u(lambda p: p.show_tags()), "Ctrl+Shift+T", menu=m)
        self._act("Convert…", u(lambda p: p.show_convert()), menu=m)
        self._act("Copy to a phone or USB…", u(lambda p: p.show_carry()), menu=m)
        self._act("Audio CD…", u(lambda p: p.show_cd()), menu=m)
        self._act("Your own server…", u(lambda p: p.show_servers()), menu=m)
        self._act("Audiobooks…", u(lambda p: p.show_books()), "Ctrl+Shift+B", menu=m)
        self._act("Alarm clock…", u(lambda p: p.show_alarms()), menu=m)
        self._act("Visuals…", u(lambda p: p.show_visuals()), "Ctrl+Shift+V", menu=m)
        self._act("Mini player for music", self._music_mini, "W", menu=m)
        self._act("Music in full screen", self._music_fullscreen, "F", menu=m)
        self._act("Shuffle", u(lambda p: p.player.set_shuffle(not p.player.queue.shuffle)), "Ctrl+Shift+H", menu=m)
        self._act("Surprise me", u(lambda p: p.surprise()), "Ctrl+Shift+J", menu=m)
        self._act("Close what's open", self._music_escape, "Esc")
        self._act("Back", u(lambda p: p.browse.go_back()), ["Alt+Left", "Back"])
        m.addSeparator()
        look = m.addMenu("Music look")
        look.aboutToShow.connect(lambda: (self._empty_menu(look), self.music.fill_looks(look)))
        for i, name in enumerate(("Library", "Studio", "Stage")):
            self._act(f"{name} look", u(lambda p, i=i: p.set_look(i)), f"Ctrl+Alt+{i + 1}")
        sound = m.addMenu("Sound")
        sound.aboutToShow.connect(lambda: (self._empty_menu(sound), self.music.fill_sound(sound)))
        order = m.addMenu("Shuffle and radio")
        order.aboutToShow.connect(lambda: (self._empty_menu(order), self.music.fill_order(order)))
        m.addSeparator()
        self._act("Search music", u(lambda p: p.focus_search()), "Ctrl+F", menu=m)
        self._act("Look for new music", u(lambda p: p.rescan()), "F5", menu=m)
        self._act("Read all tags again", u(lambda p: p.rescan(True)), menu=m)
        self._act("Scan this PC for music", u(lambda p: p.scan_pc()), menu=m)
        self._act("Where to look for music…", u(lambda p: p.edit_folders()), menu=m)
        self._act("Open a playlist file…", u(lambda p: p.import_playlist()), menu=m)
        self._music_actions = self.actions()[first:]
        m = mb.addMenu("&Help")
        self._act("&Keyboard shortcuts", self.show_shortcuts, "F1", menu=m)
        self._act("Check for &updates…", self.check_updates, menu=m)
        m.addSeparator()
        self._act("&About Lyrelight", self.show_about, menu=m)

        # ☰: every menu, one under the other
        self.main_menu = QMenu(self)
        self.main_menu.setAccessibleName("Menu")
        self._menus = mb.menus
        for m in self._menus:
            self.main_menu.addMenu(m)
        self._menu_icons()
        self.menu_letters = {t[t.index("&") + 1].lower() for t in (m.title() for m in self._menus) if "&" in t[:-1]}
        self.main_menu.aboutToShow.connect(lambda: self.tabs.btn_menu.set_open(True))
        self.main_menu.aboutToHide.connect(lambda: self.tabs.btn_menu.set_open(False))
        self.tabs.btn_menu.clicked.connect(lambda: self.show_main_menu())

        # everything that works on the open video or the timeline; off while the media browser shows, so its keys
        # (letters, arrows, Space, Delete…) stay free for the list and the search box
        always = {"&Open video…", "&Import media to pool…", "&New project", "Open &project…", "&Save project", "Save project &as…",
                  "&Export timeline…", "E&xit", "&Media browser",
                  "P&layer", "M&usic", "Screen saver &now", "&Fullscreen", "Back to the window", "&Settings…", "Open snapshot folder", "Clear thumbnail / waveform cache", "Remove speech models…", "&Keyboard shortcuts",
                  "Forget where videos were stopped", "Continue videos where they were stopped",
                  "Play the next video automatically", "Open videos in movie mode", "Add to the &queue…",
                  "&Accessibility…", "Caption st&yle…", "Next part of the window", "Previous part of the window",
                  "Check for &updates…", "&About Lyrelight", "Make Lyrelight the &default player…",
                  "Add \"Open with Lyrelight\" to Explorer", "Remove Explorer integration"}
        self._player_actions = [a for a in self.actions() if a.text() not in always and a not in self._music_actions]

    def _menu_icons(self):
        for m, name in zip(self._menus, ("open", "edit", "play", "volume", "cc", "view", "tools", "note", "help")):
            m.menuAction().setIcon(theme.glyph_icon(name))

    def show_main_menu(self, keyboard: bool = False, letter: str = ""):
        """☰'s menu, below the button; from the keyboard with its first menu chosen, or the menu with that letter open."""
        m, b = self.main_menu, self.tabs.btn_menu
        if m.isVisible():
            m.close()
            return
        if not b.isVisible():
            return
        m.popup(b.mapToGlobal(QPoint(0, b.height() + 4)))
        if letter:
            QApplication.sendEvent(m, QKeyEvent(QEvent.KeyPress, Qt.Key_A + ord(letter) - ord("a"), Qt.NoModifier, letter))
        elif keyboard:
            first = next((a for a in m.actions() if a.isEnabled() and not a.isSeparator()), None)
            if first is not None:
                m.setActiveAction(first)

    def _connect(self):
        self.tabs.currentChanged.connect(lambda i: (self.show_browser, self.show_player, self.show_music)[i]())
        self.browser.openRequested.connect(self._open_from_browser)
        self.browser.restartRequested.connect(lambda p: self._open_from_browser(p, start=0.0))
        self.browser.movieRequested.connect(lambda p: self._open_from_browser(p, movie=True))
        self.browser.queueRequested.connect(self.queue_add)
        self.browser.playQueueRequested.connect(self.play_queue)
        self.browser.movieToggled.connect(self._set_movie_always)
        self.playq.changed.connect(self._on_queue)
        self.qpanel.play.connect(self._play_queued)
        self.qpanel.filesDropped.connect(lambda f: self.queue_add(f, False))
        self.qpanel.closed.connect(self._movie_hold)
        mv = self.movie
        mv.playToggled.connect(self._movie_click)
        mv.skipRequested.connect(self._movie_skip)
        mv.seekRequested.connect(lambda t: self._on_seekbar(t, False))
        mv.scrubStarted.connect(self._scrub_start)
        mv.scrubEnded.connect(self._scrub_end)
        mv.nextRequested.connect(lambda: self.step_video(1))
        mv.previousRequested.connect(lambda: self.step_video(-1))
        mv.backRequested.connect(self.show_browser)
        mv.volumeRequested.connect(self.transport.vol.setValue)
        mv.muteToggled.connect(lambda: self.viewer.set_mute(not self.viewer.muted))
        mv.queueRequested.connect(self._movie_queue)
        mv.tracksRequested.connect(self._movie_tracks)
        mv.speedRequested.connect(self._movie_speed)
        mv.fullscreenToggled.connect(self.toggle_fullscreen)
        mv.menuRequested.connect(self._viewer_menu)
        mv.filesDropped.connect(self._on_files_dropped)
        mv.blackReached.connect(self._movie_black)
        mv.enhanceRequested.connect(self._movie_enhance)
        mv.chaptersRequested.connect(self._movie_chapters)
        mv.miniRequested.connect(self.toggle_mini)
        mv.saverRequested.connect(self.toggle_saver)
        self.tabs.btn_saver.clicked.connect(self.toggle_saver)
        self.tabs.btn_full.clicked.connect(self.full_screen)
        self.tabs.btn_settings.clicked.connect(lambda: self.show_settings())
        self.film_corner.saver.connect(self.toggle_saver)
        self.film_corner.full.connect(self.toggle_fullscreen)
        self.saver.woken.connect(self._saver_woken)
        self.transport.miniRequested.connect(self.toggle_mini)
        self.transport.emptyClicked.connect(self._on_bar_clicked)
        self.enh.changed.connect(self._on_enh_changed)
        self.access.changed.connect(self._on_access_changed)
        self.epanel.accessRequested.connect(self.show_access)
        self.viewer.subText.connect(self._on_sub_text)
        self.viewer.pausedOutside.connect(self._on_paused_outside)
        self.speaker.speaking.connect(lambda on: self.viewer.set_prop(
            "volume-gain", "-9" if on and self.access["speak_duck"] else "0"))
        self.viewer.overlay.said.connect(lambda t: access.announce(self.viewer, t))
        self.statusBar().messageChanged.connect(lambda t: access.announce(self, t))
        self.epanel.closed.connect(self._movie_hold)
        self.epanel.sleepChosen.connect(self.sleep.set)
        self.applier.motionGaveUp.connect(lambda: self.viewer.overlay.osd("Smoother motion can't keep up on this screen, so it's off", 5))
        self.crops.found.connect(self._on_crop)
        self.segfinder.found.connect(self._on_segments)
        self.skipper.offer.connect(self._on_skip_offer)
        self.skipper.skipTo.connect(self._on_skip)
        self.skip_button.clicked.connect(lambda: self.skipper.skip_now(self.viewer.duration))
        self.stay_button.clicked.connect(lambda: (self.sleep.add(15), self.stay_button.hide()))
        self.still_card.answered.connect(self._on_still)
        self.sleep.changed.connect(self._on_sleep_changed)
        self.sleep.fading.connect(self._on_sleep_fading)
        self.sleep.warned.connect(lambda s: self.stay_button.offer("Sleep timer: keep watching"))
        self.sleep.done.connect(self._on_sleep_done)
        self.viewer.audioChanged.connect(self.applier.apply_sound)
        self.eq.changed.connect(self.applier.apply_sound)
        self.epanel.equalizerRequested.connect(self.show_equalizer)
        self.qpanel.openRequested.connect(self._load_playlist)
        self.qpanel.saveRequested.connect(self._save_playlist)
        self.viewer.buffering.connect(self._on_buffering)
        self._discReady.connect(self._on_disc_ready, Qt.QueuedConnection)
        self.viewer.muteChanged.connect(self._on_muted)
        mv.touched.connect(self.still.reset)
        QApplication.instance().applicationStateChanged.connect(lambda _s: self._update_dim())
        self.tracks.btn_make.clicked.connect(self._movie_captions)
        self.transport.queueToggled.connect(self._movie_queue)
        self.transport.movieRequested.connect(self.enter_movie)
        self.browser.editRequested.connect(self._edit_from_browser)
        self.browser.openFileRequested.connect(self.open_dialog)
        v, t = self.viewer, self.transport
        v.timeChanged.connect(self._on_time)
        v.durationChanged.connect(lambda d: (self._on_time(v.time_pos), self._movie_sync()))
        v.pauseChanged.connect(self._on_pause)
        v.muteChanged.connect(t.set_muted)
        v.muteChanged.connect(lambda _: self._movie_sync())
        v.fileLoaded.connect(self._on_file_loaded)
        v.fileEnded.connect(self._on_file_ended)
        v.eofChanged.connect(self._on_eof)
        v.tracksChanged.connect(self._update_cc)
        for sig in (v.pauseChanged, v.eofChanged, v.fileLoaded, self.pages.currentChanged):
            sig.connect(lambda *_: self.saver.check())
        for sig in (v.pauseChanged, v.fileLoaded, v.videoParamsChanged):
            sig.connect(self._update_awake)
        for sig in (v.pauseChanged, v.eofChanged, v.fileLoaded, self.pages.currentChanged):
            sig.connect(self._apply_on_top)
        for sig in (v.pauseChanged, v.fileLoaded, v.fileEnded, v.eofChanged, v.durationChanged, v.speedChanged, v.seekFinished):
            sig.connect(self._media_touch)
        self.media.thumbReady.connect(self._media_touch)
        self.media_keys.pressed.connect(self._on_media_key)
        self.taskbar.pressed.connect(self._on_taskbar_button)
        self.taskbar.schemeChanged.connect(self._on_colour_scheme)
        self.media_keys.seekRequested.connect(self._on_media_seek)
        self.upnext.play.connect(self._advance)
        self.upnext.turnedOff.connect(lambda: (self.act_autoplay.setChecked(False), self._toggle_autoplay()))
        self.transport.btn_cc.setMenu(self.m_subs)
        self.captions.started.connect(self._on_captions_started)
        self.captions.progress.connect(self._on_captions_progress)
        self.captions.updated.connect(self._on_captions_updated)
        self.captions.finished.connect(self._on_captions_finished)
        v.videoParamsChanged.connect(self._on_vparams)
        v.viewChanged.connect(self._on_view_changed)
        v.doubleClicked.connect(self.toggle_fullscreen)
        v.clicked.connect(self.toggle_play)
        v.contextMenuRequested.connect(self._viewer_menu)
        v.filesDropped.connect(self._on_files_dropped)
        v.jogRequested.connect(self.step)
        v.mouseActivity.connect(self._on_mouse_activity)

        t.playToggled.connect(self.toggle_play)
        t.stepRequested.connect(self.step)
        t.goStart.connect(self.go_start)
        t.goEnd.connect(self.go_end)
        t.speedChanged.connect(self._on_speed)
        t.volumeChanged.connect(self._on_volume)
        t.muteToggled.connect(lambda: v.set_mute(not v.muted))
        t.markIn.connect(self.mark_in)
        t.markOut.connect(self.mark_out)
        t.loopToggled.connect(self._set_loop)
        t.zoomIn.connect(lambda: v.zoom_by(1.25))
        t.zoomOut.connect(lambda: v.zoom_by(0.8))
        t.zoomFit.connect(v.zoom_fit)
        t.zoom100.connect(lambda: v.zoom_percent_to(100))
        t.pixelPeepToggled.connect(self._set_peep)
        t.snapshot.connect(self.snapshot)
        t.fullscreen.connect(self.toggle_fullscreen)
        t.infoToggled.connect(self._set_info)
        t.timeFormatToggled.connect(self.toggle_time_format)
        t.seek.seekRequested.connect(self._on_seekbar)
        t.seek.stepRequested.connect(self.step)
        t.seek.scrubStarted.connect(self._scrub_start)
        t.seek.scrubEnded.connect(self._scrub_end)

        self.media.probed.connect(self._on_probed)
        self.media.thumbReady.connect(self._on_thumb)
        self.media.waveReady.connect(lambda p, w: self.tlpanel.refresh())

        self.pool.openRequested.connect(lambda p: self.open_file(p, resume=False))
        self.pool.appendRequested.connect(self.append_whole)
        self.pool.importRequested.connect(self.import_dialog)
        self.pool.filesDropped.connect(self.import_media)

        self.tlv.seekRequested.connect(self._on_timeline_seek)
        self.tlv.selectionChanged.connect(self._on_selection)
        self.tlv.edited.connect(lambda label: self._commit(label))
        self.tlv.liveEdit.connect(self._on_live_edit)
        self.tlv.mediaDropped.connect(self._on_timeline_drop)
        self.tlv.contextAction.connect(self._on_clip_action)
        self.tlpanel.actionRequested.connect(self._on_tl_action)

        self.inspector.changed.connect(self._on_inspector)
        self.inspector.resetRequested.connect(self._reset_clip)

    def _restore_ui(self):
        geo = self.qs.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        st = self.qs.value("split_main")
        if st is not None:
            self.main_split.restoreState(st)
        st = self.qs.value("split_top")
        if st is not None:
            self.top_split.restoreState(st)
        editor = bool(self.qs.value("editor", False, type=bool))
        self.act_editor.setChecked(editor)
        self._set_editor_visible(editor)

    # ================================================================ pages
    def show_browser(self, *_):
        if self.movie.active:
            self.leave_movie()
        self._keep_full()
        self._end_smart_subs()
        if self.pages.currentIndex() == 1 and self.viewer.has_file and not self.viewer.paused:
            self._resume_on_return = True
            self.viewer.set_paused(True)
        self.upnext.cancel()
        self.qpanel.close_panel()
        self._save_position()
        self._set_page(0)
        self.setWindowTitle(paths.APP_NAME)

    def show_player(self, *_, resume: bool = True):
        was_browser = self.pages.currentIndex() != 1
        self._set_page(1)
        if was_browser:
            # the rest of a double-click in the browser must not reach the video (pause / fullscreen)
            self.viewer.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            QTimer.singleShot(QApplication.doubleClickInterval() + 50,
                              lambda: self.viewer.setAttribute(Qt.WA_TransparentForMouseEvents, False))
            if self.mode == "timeline":
                self.setWindowTitle(f"Timeline — {paths.APP_NAME}")
            elif self.source_path:
                self.setWindowTitle(f"{sources.full_name(self.source_path)} — {paths.APP_NAME}")
            if resume and self._resume_on_return and self.viewer.has_file:
                self.viewer.set_paused(False)
        self._resume_on_return = False
        self.viewer.setFocus()

    # ---- music
    @property
    def music(self):
        if self._music is None:
            from .music.page import LOOKS, MusicPage
            from .music.ui import Switch
            p = self._music = MusicPage(self.qs, self.eq, lambda: self.movie.hide_after, self)
            p.alarms = self.alarms
            self._music_holder.layout().addWidget(p)
            s = self.tabs.switch = Switch(LOOKS, h=20)
            s.setParent(self.tabs)
            s.chosen.connect(p.set_look)
            s.set(p.look)
            p.lookChanged.connect(s.set)
            p.immersive.connect(self._on_immersive)
            p.playlistsChanged.connect(self.taskbar.recent_changed)
            p.miniRequested.connect(self._music_mini)
            p.fullRequested.connect(self._music_fullscreen)
            p.saverRequested.connect(self.toggle_saver)
            p.set_full(self._music_full is not None)
            p.equalizerRequested.connect(self.show_equalizer)
            p.told.connect(lambda t: self.statusBar().showMessage(t, 5000))
            p.stateChanged.connect(self._on_music_state)
            p.player.started.connect(self._on_music_started)
            access.make_keyboard(s)
            self.tabs._place()
        return self._music

    def show_music(self, *_):
        if self._mini.active:
            self.toggle_mini()
        if self.movie.active:
            self.leave_movie()
        self._keep_full()
        self._end_smart_subs()
        if self.pages.currentIndex() == 1 and self.viewer.has_file and not self.viewer.paused:
            self._resume_on_return = True
            self.viewer.set_paused(True)
        self.upnext.cancel()
        self.qpanel.close_panel()
        self._save_position()
        p = self.music
        self._set_page(2)
        p.begin()
        self._music_title()
        if self._music_waits:
            self._music_waits = False
            if p.player.playing and p.player.paused:
                p.player.set_paused(False)

    def _music_title(self):
        if self._music is not None and self.pages.currentIndex() == 2:
            t = self._music.title()
            self.setWindowTitle(f"{t} — {paths.APP_NAME}" if t else paths.APP_NAME)

    def _on_music_state(self):
        self._music_title()
        self._media_touch()
        self.saver.check()

    def _on_music_started(self):
        self._music_first, self._music_waits = True, False
        self._slept = False
        if self.viewer.has_file and not self.viewer.paused:
            self._resume_on_return = False
            self.viewer.set_paused(True)
        self._media_touch()

    def _music_playing(self) -> bool:
        p = self._music
        return p is not None and p.player.playing and not p.player.paused

    def _pause_music(self):
        if self._music_playing():
            self._music_waits = True
            self._music.player.set_paused(True)

    def _on_immersive(self, _on: bool = False):
        self._bars()

    def _bars(self):
        """What shows above and below the page. In full screen the tabs stay, with their buttons, except over a film; the Stage's now playing
        has the whole window."""
        i, full = self.pages.currentIndex(), self._music_full is not None
        if not self.movie.active:
            whole = i == 2 and self._music is not None and self._music.immersed
            film = i == 1 and self._saver_full is None and self.isFullScreen()
            self.statusBar().setVisible(not (full or film or whole))
            self.tabs.setVisible(not (film or whole))
        self.act_leave.setEnabled(i == 0 and full)
        self._say_full()

    def _say_full(self):
        """The buttons for full screen: what they do now."""
        on = self.isFullScreen() and self._saver_full is None
        self.tabs.set_full(on)
        self.transport.set_full(on)
        if self._music is not None:
            self._music.set_full(on)
        if self.movie.active or not on or self.pages.currentIndex() != 1:
            self.film_corner.want(False)

    def full_screen(self, *_):
        """Full screen or not, whatever page it is."""
        if self._mini.active or self.pages.currentIndex() == 1:
            self.toggle_fullscreen()
        else:
            self._music_fullscreen()

    def _music_fullscreen(self, *_):
        """The same for the pages without a film."""
        self.saver.left()
        if self._music_full is not None:
            maxed, self._music_full = self._music_full, None
            self._exit_full(maxed)
        else:
            self._music_full = self.isMaximized()
            self._enter_full()
        self._bars()

    def _keep_full(self):
        """From a film in full screen to another page: that has the whole screen now."""
        self.saver.left()
        if self.isFullScreen() and self._music_full is None:
            self._fs_timer.stop()
            self.transport.show()
            self.viewer.unsetCursor()
            self.tracks.hide()
            self.epanel.close_panel()
            editor, maxed = self._fs_restore or (False, False)
            self._set_editor_visible(editor)
            self._music_full = maxed

    def _film_full(self):
        """From another page in full screen to a film: that has the whole screen now."""
        maxed, self._music_full = self._music_full, None
        self._fs_restore = (self.act_editor.isChecked(), maxed)
        self._set_editor_visible(False)
        self._fs_moved, self._fs_hidden_from = time.monotonic(), None
        self._fs_timer.start()

    def _music_escape(self, *_):
        if not self.music.leave() and self._music_full is not None:
            self._music_fullscreen()

    def _browser_escape(self, *_):
        s = self.browser.search
        if s.hasFocus() and s.text():
            s.clear()
        elif self._music_full is not None:
            self._music_fullscreen()

    def _music_mini(self, *_):
        p = self.music
        if p.mini is None:
            from .music.page import MiniMusic
            p.mini = MiniMusic(p)
            p.mini.closed.connect(self._music_mini)
        if p.mini.isVisible():
            p.mini.hide()
            if not self._closing:
                self.show()
                if self.isMinimized():
                    self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
                self.raise_()
                self.activateWindow()
        else:
            if self._music_full is not None:
                self._music_fullscreen()
            p.mini.place()
            p.mini.show()
            self.hide()
            p.mini.activateWindow()

    def _set_page(self, i: int):
        self.saver.left()
        if i == 1 and self._music_full is not None:
            self._film_full()
        self.pages.setCurrentIndex(i)
        self.tabs.blockSignals(True)
        self.tabs.setCurrentIndex(i)
        self.tabs.blockSignals(False)
        for a in (*self._player_actions, self.m_audio.menuAction(), self.m_subs.menuAction()):
            a.setEnabled(i == 1)
        for a in (*self._music_actions, self.m_music.menuAction()):
            a.setEnabled(i == 2)
        self.act_eq.setEnabled(i >= 1)
        self.tabs.show_looks(i == 2)
        self.lbl_media.setVisible(i == 1)
        self.browser.set_active(i == 0)
        if i == 2 and self._music is not None and self._music._started:
            self._music._show_look()
        self._bars()

    def _edit_from_browser(self, path: str):
        self.import_media([path])
        self.show_player(resume=False)
        if self.isFullScreen():
            self._leave_full()
        if not self.act_editor.isChecked():
            self.act_editor.setChecked(True)
            self.toggle_editor()
        if not self.source_path:
            self.open_file(path, resume=False)
            self.viewer.set_paused(True)

    # ================================================================ file handling
    def open_dialog(self):
        start = self.qs.value("last_dir", str(Path.home() / "Videos"))
        files, _ = QFileDialog.getOpenFileNames(self, "Open video", start, paths.media_file_filter(lists=True))
        if files:
            self.qs.setValue("last_dir", os.path.dirname(files[0]))
            self.open_any(files)

    def open_any(self, files: list[str]) -> bool:
        """Files, folders, playlists, discs and links, in any mixture. Returns whether something plays now."""
        if files and not self.act_editor.isChecked() and all(paths.is_music_file(f) and os.path.isfile(f) for f in files):
            self.show_music()
            self.music.open_files([os.path.abspath(f) for f in files])
            return False
        out, subs, lists, left = [], [], 0, 0
        for f in files:
            if sources.is_link(f) or sources.is_disc(f):
                out.append(f)
            elif f.lower().endswith(".egproj"):
                self.open_project(f)
                return True
            elif sources.is_playlist(f):
                try:
                    found, missing = sources.read_playlist(f)
                except sources.NotAPlaylist as e:
                    if str(e) == "stream":
                        out.append(f)  # one video in pieces
                    else:
                        QMessageBox.information(self, "Open playlist", f"{os.path.basename(f)}\n\n{e}")
                    continue
                out += found
                left += missing
                lists += 1
            elif discs.maybe(f):
                self.open_disc(f)  # on its own, once it has been looked at
                return False
            else:
                out += self._expand([f])
        stems = {os.path.splitext(norm(f))[0] for f in out if f.lower().endswith(".idx")}
        subs = [f for f in out if paths.is_subtitle_file(f)
                and not (f.lower().endswith(".sub") and os.path.splitext(norm(f))[0] in stems)]  # .idx brings its .sub
        out = [f for f in out if not paths.is_subtitle_file(f)]
        if not out:
            if subs:
                self._add_subtitles(subs)
            elif lists:
                QMessageBox.information(self, "Open playlist", "None of the videos on the playlist are here.")
            return False
        if lists:
            self.play_queue(out)
            self.statusBar().showMessage(f"Playlist: {len(out)} video{'' if len(out) == 1 else 's'}"
                                         + (f", {left} left out (not there, or nothing to play)" if left else ""), 8000)
        else:
            for f in out[1:]:
                self.import_media([f])
            self.open_file(out[0], playlist=out)
        self._pending_subs = subs
        return bool(self.source_path)

    def open_link(self):
        clip = sources.clean_link(QApplication.clipboard().text()[:5000])
        text, ok = QInputDialog.getText(self, "Open web link", "The address of a video or stream. Web pages that only show "
                                        "a video, such as YouTube's, can't be opened.", text=clip)
        if not ok or not text.strip():
            return
        link = sources.clean_link(text)
        if not link:
            QMessageBox.information(self, "Open web link", "This isn't a link Lyrelight can open. It should start with "
                                    "https://, http://, rtsp:// or rtmp://.")
            return
        self.open_any([link])

    def open_disc(self, path: str):
        self._look_at_disc(lambda: discs.look(path), "", lambda name: self.open_file(name))

    def _look_at_disc(self, find, number: str, then):
        """Finds out in the background whether it's a disc that can be played; then(its name) when it is."""
        self._disc_token += 1
        self._disc_then = then
        self.show_player(resume=False)
        self.viewer.overlay.osd("Looking at the disc…", 90)

        def work(token=self._disc_token):
            name, problem = "", ""
            try:
                disc = find()
                if disc is None:
                    problem = "none"
                elif discs.check(disc):
                    name = disc.name(number or "longest")
                else:
                    problem = "damaged"
            except discs.DiscError as e:
                problem = str(e)
            except Exception:  # whatever a damaged disc does
                problem = "unreadable"
            try:
                self._discReady.emit(token, name, problem)
            except RuntimeError:
                pass  # the player is gone
        threading.Thread(target=work, name="disc", daemon=True).start()

    def _on_disc_ready(self, token: int, name: str, problem: str):
        if token != self._disc_token or self._closing:
            return  # something else was opened meanwhile
        self.viewer.overlay.osd("", 0.05)
        then, self._disc_then = self._disc_then, None
        if problem:
            self.movie.fade_in()
            QMessageBox.information(self, "Open disc", discs.MESSAGES.get(problem, discs.MESSAGES["unreadable"]))
        elif then is not None:
            self._good_discs.add(sources.disc_parts(name)[3])
            then(name)
            if self._disc_movie and self.source_path == name:
                self.enter_movie()
        self._disc_movie = False

    def _fill_disc_menu(self):
        m = self.disc_menu
        self._empty_menu(m)
        for d in discs.optical_drives():
            m.addAction(f"Disc in drive {d[:2]}", lambda p=d: self.open_disc(p))
        m.addAction("Disc image (ISO)…", self._open_image)
        m.addAction("Disc folder…", self._open_disc_folder)

    def _open_image(self):
        f, _ = QFileDialog.getOpenFileName(self, "Open disc image", self.qs.value("last_dir", str(Path.home() / "Videos")),
                                           "Disc images (*.iso *.img *.udf);;All files (*.*)")
        if f:
            self.qs.setValue("last_dir", os.path.dirname(f))
            self.open_disc(f)

    def _open_disc_folder(self):
        d = QFileDialog.getExistingDirectory(self, "The folder with VIDEO_TS or BDMV in it",
                                             self.qs.value("last_dir", str(Path.home() / "Videos")))
        if d:
            self.open_disc(d)

    def _fill_titles(self):
        m = self.titles_menu
        self._empty_menu(m)
        v, disc = self.viewer, discs.of(self.source_path) if sources.is_disc(self.source_path) else None
        now = v.prop("current-edition", -1)
        for t in (v.prop("edition-list", []) or [])[:400]:
            length = re.search(r"\((\d+):(\d+):(\d+)", t.get("title") or "")
            number, sec = t.get("id"), sum(int(x) * k for x, k in zip(length.groups(), (3600, 60, 1))) if length else 0
            if disc is None or not isinstance(number, int) or sec < 10:
                continue
            a = m.addAction(f"Title {number + 1}    {length_text(sec)}", lambda n=number: self.open_file(disc.name(str(n))))
            a.setCheckable(True)
            a.setChecked(number == now)
        if m.isEmpty():
            m.addAction("No other titles").setEnabled(False)

    def _on_buffering(self, percent: int):
        if not sources.is_link(self.source_path):
            return
        self.viewer.overlay.osd(f"Loading…  {percent} %" if percent > 0 else "Loading…" if percent == 0 else "", 30 if percent >= 0 else 0.05)

    # ---- playlists, favourites, the watch list
    def _load_playlist(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Add a playlist to the queue", self.qs.value("last_dir", str(Path.home() / "Videos")),
                                                "Playlists (*.m3u8 *.m3u *.pls *.xspf);;All files (*.*)")
        found, left = [], 0
        for f in files:
            self.qs.setValue("last_dir", os.path.dirname(f))
            try:
                a, b = sources.read_playlist(f)
            except sources.NotAPlaylist as e:
                a, b = ([f], 0) if str(e) == "stream" else ([], 0)
                if not a:
                    QMessageBox.information(self, "Open playlist", f"{os.path.basename(f)}\n\n{e}")
            found += a
            left += b
        if found:
            self.queue_add(found)
        if left:
            self.statusBar().showMessage(f"{left} left out (not there, or nothing to play)", 6000)

    def _save_playlist(self):
        f, _ = QFileDialog.getSaveFileName(self, "Save the queue as a playlist", os.path.join(
            self.qs.value("last_dir", str(Path.home() / "Videos")), "Playlist.m3u8"), "Playlist (*.m3u8)")
        if not f:
            return
        if Path(f).suffix.lower() not in (".m3u8", ".m3u"):
            f += ".m3u8"
        try:
            n = sources.write_playlist(f, self.playq.items, {p: self.qpanel.lengths.get(norm(p), 0) for p in self.playq.items})
            self.viewer.overlay.osd(f"Playlist saved: {n} video{'' if n == 1 else 's'}", 2)
        except OSError as e:
            QMessageBox.warning(self, "Save playlist", f"The playlist couldn't be saved.\n\n{e.strerror or e}")

    def _sync_lists(self):
        on = self.mode == "source" and bool(self.source_path)
        for a, kind in ((self.act_fav, "favourites"), (self.act_later, "later")):
            a.setEnabled(on)
            a.setChecked(on and self.lists.has(kind, self.source_path))
        self.titles_menu.menuAction().setVisible(on and sources.is_disc(self.source_path))

    def _toggle_list(self, kind: str):
        if self.pages.currentIndex() == 0:
            self.browser.toggle_list(kind)
        elif self.mode == "source" and self.source_path:
            on = self.lists.toggle(kind, self.source_path)
            name = {"favourites": "favourites", "later": "the watch list"}[kind]
            self.viewer.overlay.osd(f"Added to {name}" if on else f"Removed from {name}", 1.5)
        self._sync_lists()

    def import_dialog(self):
        start = self.qs.value("last_dir", str(Path.home() / "Videos"))
        files, _ = QFileDialog.getOpenFileNames(self, "Import media", start, paths.media_file_filter())
        if files:
            self.qs.setValue("last_dir", os.path.dirname(files[0]))
            self.import_media(files)

    def import_media(self, files: list[str]):
        for f in self._expand(files):
            if sources.is_file(f) and self.pool.add(f):
                self.media.request(f)

    def _expand(self, files: list[str]) -> list[str]:
        out = []
        for f in files:
            if not sources.is_file(f):
                out.append(f)
            elif os.path.isdir(f):
                for name in sorted(os.listdir(f), key=_natural_key):
                    p = os.path.join(f, name)
                    if os.path.isfile(p) and paths.is_media_file(p):
                        out.append(p)
            elif os.path.isfile(f):
                out.append(f)
        return out

    def open_file(self, path: str, start: float | None = None, resume: bool = True, playlist: list[str] | None = None):
        """Play `path`: from `start`, or where it was stopped (resume), or from the beginning."""
        if self._closing:
            return
        if not path or not sources.exists(path):
            self.viewer.overlay.osd("The disc isn't there" if sources.is_disc(path) else "File not found")
            return
        if path.lower().endswith(".egproj"):
            self.open_project(path)
            return
        if sources.is_disc(path) and sources.disc_parts(path)[3] not in self._good_discs:
            kind, number, _label, device = sources.disc_parts(path)
            self._look_at_disc(lambda: discs.look(device), number.partition("@")[0], lambda name: self.open_file(name, start, resume, playlist))
            return
        self._disc_token += 1  # a disc that's being looked at doesn't come in between any more
        if self._disc_then is not None:
            self._disc_then = None
            self.viewer.overlay.osd("", 0.05)
        self._save_position()
        self._broken = self._after_black = ""  # whatever was about to follow
        self.upnext.cancel()
        self.show_player(resume=False)
        self.import_media([path])
        if playlist is not None:
            self.playlist = list(playlist) if len(playlist) > 1 else []
        elif self.playlist and norm(path) not in {norm(q) for q in self.playlist}:
            self.playlist = []
        self._resume_note = ""
        self._end_smart_subs()
        self.skipper.set([])
        self.still_card.hide()
        self.applier.crop = ""
        if start is None and resume and self.act_resume.isChecked():
            start = self.positions.resume_point(path)
            if start is not None:
                self._resume_note = f"Continuing at {length_text(start)}   ·   Home = start over"
        self.mode = "source"
        self.reverse = False
        self.shuttle = 1.0
        self.source_path = path
        self._loaded = ""
        self._pending_subs = []
        self.viewer.time_pos, self.viewer.duration = start or 0.0, 0.0
        self.cur_seg = -1
        self.tlpanel.btn_view.setChecked(False)
        self.viewer.set_prop("play-direction", "forward")
        self.viewer.load(path, start=start, pause=False)
        self._apply_segment(-1)
        self._sync_marks()
        self._update_title_badge()
        self._add_recent(path)
        self.setWindowTitle(f"{sources.full_name(path)} — {paths.APP_NAME}")
        self.transport.seek.ticks = []
        self.playq.opened(path)
        if sources.is_link(path):
            self.viewer.overlay.osd("Opening the link…", 25)
        self._sync_lists()

    def _on_files_dropped(self, files: list[str]):
        proj = [f for f in files if f.lower().endswith(".egproj")]
        self.open_any(proj[:1] or files)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = sources.dropped(e.mimeData())
        if self.pages.currentIndex() == 2 and files and all(os.path.isdir(f) or paths.is_music_file(f) for f in files if not sources.is_link(f)):
            self.music.open_files(files)
            return
        if files and self.pages.currentIndex() == 0 and all(os.path.isdir(f) and not discs.is_folder(f) for f in files):
            self.browser.add_folders(files)  # folders dropped on the media browser join the library
            return
        self._on_files_dropped(files)

    def step_video(self, d: int):
        """For keys and buttons. Presses that come faster than videos open are added up, and only the last one is opened."""
        self._steps += d
        if not self._step_timer.isActive():
            self._do_steps()

    def _do_steps(self):
        d, self._steps = self._steps, 0
        if d and not self._closing:
            self._step_timer.start()
            self.folder_step(d)

    def folder_step(self, d: int):
        if not self.source_path:
            return
        path, way, files = "", 1 if d > 0 else -1, None
        for _ in range(min(abs(d), 1000)):
            at = path or self.source_path
            if files is None and at not in self.playq:
                files = self._siblings()
            found = self._neighbour(way, at, files)
            if not found:
                break
            path = found
        if path:
            self.open_file(path)
        else:
            self.viewer.overlay.osd("No more videos here")

    def _neighbour(self, d: int, at: str = "", files: list[str] | None = None) -> str | None:
        """The next (1) or previous (-1) video: of the queue, the list it was opened from, or else its folder."""
        at = at or self.source_path
        queued = self.playq.following(at, d)
        if queued or at in self.playq:
            return queued
        return self._beside(d, self._siblings() if files is None else files, at)

    def _siblings(self) -> list[str]:
        """The list this video was opened from, or its folder."""
        here = norm(self.source_path)
        if here in {norm(f) for f in self.playlist}:
            return self.playlist
        if not sources.is_file(self.source_path):
            return []
        folder = os.path.dirname(self.source_path)
        try:
            return [os.path.join(folder, f) for f in sorted(os.listdir(folder), key=_natural_key) if paths.is_media_file(f)]
        except OSError:
            return []

    def _around(self) -> tuple[bool, bool]:
        """Whether there's a video before and after this one. Finding out can mean listing a folder, so it's remembered."""
        key = (self.source_path, tuple(self.playq.items), self.playq.repeat, tuple(self.playlist))
        if key != self._around_key:
            self._around_key = key
            if not self.source_path:
                self._around_has = (False, False)
            elif self.source_path in self.playq:
                self._around_has = (bool(self._neighbour(-1)), bool(self._neighbour(1)))
            else:
                files = self._siblings()
                self._around_has = (bool(self._beside(-1, files)), bool(self.playq.following(self.source_path) or self._beside(1, files)))
        return self._around_has

    def _beside(self, d: int, files: list[str], at: str = "") -> str | None:
        here = norm(at or self.source_path)
        keys = [norm(f) for f in files]
        if here not in keys:
            return None
        i = keys.index(here) + d
        while 0 <= i < len(files):
            if sources.exists(files[i]):
                return files[i]
            i += d
        return None

    # ---------------------------------------------------------------- where videos were stopped, what comes next
    def _audio_only(self) -> bool:
        return not self.viewer.has_video or (self.mode == "source" and paths.is_audio_file(self.source_path))

    def _save_position(self):
        v = self.viewer
        if self.mode == "source" and self._loaded and self._loaded == self.source_path and self.act_resume.isChecked():
            if not (sources.is_link(self.source_path) and v.prop("partially-seekable")):  # a live stream has no place to go back to
                self.positions.update(self.source_path, v.duration if v.eof else v.time_pos, v.duration, self._audio_only())
            where = self.positions.get(self.source_path)
            if where is not None and where.done:
                self.lists.finished(self.source_path)
        if time.monotonic() - self._pos_disk > 30:
            self._pos_disk = time.monotonic()
            self.positions.save()

    def _toggle_resume(self):
        self.qs.setValue("resume", self.act_resume.isChecked())

    def _forget_positions(self):
        self.positions.clear()
        self.positions.save()
        self.browser.positions_changed()
        self.statusBar().showMessage("Every video starts at the beginning again", 4000)

    def _toggle_autoplay(self):
        self.qs.setValue("autoplay", self.act_autoplay.isChecked())
        if not self.act_autoplay.isChecked():
            self.upnext.cancel()

    def _on_eof(self, eof: bool):
        if self._closing:
            return
        self._update_awake()
        self.movie.set_ended(eof)
        self.movie.still = False
        self.movie.refresh()
        if not eof:
            self.upnext.cancel()
            return
        self._save_position()
        if (self.mode != "source" or not self._loaded or self.loop_on or self.reverse or self.viewer.want_paused
                or self.act_editor.isChecked() or self.pages.currentIndex() != 1):
            return
        if self.sleep.video_ended():
            return
        here = self.source_path in self.playq
        if here and self.playq.repeat == "one":
            self.viewer.set_paused(False)
            return
        path = self.playq.following(self.source_path)
        if (path or self.act_autoplay.isChecked()) and self.enh["still"] and self.still.ask_before_next():
            self._still_next = path or self._neighbour(1) or ""
            if self._still_next:
                self.still_card.ask(Path(self._still_next).stem)
                self.movie.still = True
                return
        if path and self.access["patience"] != "wait":  # queued videos follow straight away
            self._advance(path)
        elif here and not path:
            self.viewer.overlay.osd("That was the last video in the queue", 4)
        elif path or (self.act_autoplay.isChecked() and (path := self._neighbour(1))):
            picture = thumbnail_file(path, THUMB_WIDTH)
            self.upnext.lift = 160 if self.movie.active else 18
            self.upnext.offer(path, str(picture) if picture.exists() else "")
            self.movie.still = True

    def _update_awake(self, *_):
        v = self.viewer
        playing = v.has_file and not v.paused and not v.eof
        power.keep_awake("playback", system=playing,
                         display=playing and not self._audio_only() and self.isVisible() and not self.isMinimized())

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.ThemeChange:            # Windows' settings changed: its own fonts may be back (theme.keep_fonts)
            QTimer.singleShot(0, theme.keep_fonts)
        if e.type() == QEvent.WindowStateChange and hasattr(self, "_pos_timer"):
            self._update_awake()
            self._update_dim()

    def _add_recent(self, path):
        rec = [p for p in (self.qs.value("recent", []) or []) if p != path]
        if isinstance(rec, str):
            rec = [rec]
        rec.insert(0, path)
        self.qs.setValue("recent", rec[:15])
        self.taskbar.recent_changed()

    def _fill_recent(self):
        self.recent_menu.clear()
        rec = self.qs.value("recent", []) or []
        if isinstance(rec, str):
            rec = [rec]
        for p in rec:
            a = self.recent_menu.addAction((sources.title(p) if sources.is_disc(p) else p).replace("&", "&&"))
            a.setEnabled(sources.there(p))
            a.triggered.connect(lambda _=False, f=p: self.open_file(f))
        if not rec:
            self.recent_menu.addAction("(empty)").setEnabled(False)
        else:
            self.recent_menu.addSeparator()
            self.recent_menu.addAction("Clear list", self._clear_recent)

    def _clear_recent(self):
        self.qs.setValue("recent", [])
        self.taskbar.recent_changed()

    # ================================================================ mpv state → UI
    def fps(self) -> float:
        if self.mode == "timeline":
            return self.tlv.fps or 30.0
        return self.viewer.frame_rate()

    def _display_pos_dur(self) -> tuple[float, float]:
        v = self.viewer
        if self.mode == "timeline":
            pos, _ = self.tl.edl_to_timeline(v.time_pos)
            return pos, self.tl.duration
        return v.time_pos, v.duration

    def _on_time(self, t: float):
        if self.mode == "timeline":
            pos, seg = self.tl.edl_to_timeline(t)
            if seg != self.cur_seg:
                self._apply_segment(seg)
            self.tlv.set_playhead(pos, follow=not self.viewer.paused)
            dur = self.tl.duration
        else:
            pos, dur = t, self.viewer.duration
            if self._smart_subs is not None and self._smart_subs[0] is not None and t > self._smart_subs[0]:
                self._end_smart_subs()
            if self.skipper.segments and not self.viewer.paused and not self.act_editor.isChecked():
                self.skipper.at(t, dur, {"intro": self.enh["skip_intro"], "credits": self.enh["skip_credits"]})
        if self.movie.active:
            if self.movie._drag != "bar":
                self.movie.set_time(pos, dur)
            return
        self.transport.seek.fps = self.fps()
        self.transport.seek.set_state(pos, dur)
        self._update_time_label(pos, dur)

    def _update_time_label(self, pos, dur):
        fps = self.fps()
        txt = f"{fmt_timecode(pos, fps)} / {fmt_timecode(dur, fps)}"
        if self.show_frames:
            txt += f"    F {frame_of(pos, fps):,} / {frame_of(dur, fps):,}"
        self.transport.lbl_time.setText(txt)

    def _on_pause(self, paused: bool):
        if not paused:
            self._slept = False
            if self.viewer.has_file and self.pages.currentIndex() == 1:
                self._music_first = False
                self._pause_music()
        self.transport.set_playing(not paused and self.viewer.has_file)
        self.movie.set_paused(paused)
        if paused:
            self.viewer.overlay.update()
            self.speaker.stop()
        if self._loaded and not self.viewer.eof:
            access.announce(self.viewer, "Paused" if paused else "Playing")

    def _on_file_loaded(self, path: str):
        v = self.viewer
        self.cur_seg = -1
        if self.pages.currentIndex() == 1 and not v.paused:
            self._music_first = False
            self._pause_music()
        if self.pages.currentIndex() != 1 and not v.paused:  # switched to another page while it was loading
            v.set_paused(True)
            self._resume_on_return = True
        self.transport.set_playing(not v.paused)
        if self.mode == "source":
            self._loaded = self.source_path
            if sources.is_link(self.source_path):
                self._name_link()
            if self.movie.active:
                sec = float(v.prop("duration", 0) or 0)
                note = self._resume_note.split("   ")[0] or (length_text(sec) if sec else "")
                self.movie.show_card(self._nice_title(), note)
                QTimer.singleShot(160, self.movie.fade_in)
            elif self._resume_note:
                v.overlay.osd(self._resume_note, 3.5)
            self._resume_note = ""
            self._attach_subtitles()
            self._prefer_tracks()
            QTimer.singleShot(350, lambda p=self.source_path: self._after_load(p))
            chapters = v.prop("chapter-list", []) or []
            self.transport.seek.ticks = [float(c.get("time", 0)) for c in chapters if c.get("time")]
            self._apply_segment(-1)
            self._set_loop(self.loop_on)
        else:
            self.transport.seek.ticks = self.tl.edit_points()[1:-1]
        self._update_cc()
        self._on_time(v.time_pos)
        self._movie_sync()

    def _name_link(self):
        """Streams say what they are."""
        v = self.viewer
        v.overlay.osd("", 0.05)
        tags = {str(k).lower(): x for k, x in (v.prop("metadata") or {}).items()}
        name = tags.get("title") or tags.get("icy-name") or ""
        if isinstance(name, str) and name:
            sources.set_title(self.source_path, name)
            self.setWindowTitle(f"{sources.full_name(self.source_path)} — {paths.APP_NAME}")

    def _on_file_ended(self, reason: int, msg: str):
        if msg:
            self._broken = self.source_path
            what = self.source_path if self.mode == "source" else ""
            self.viewer.overlay.osd("This link couldn't be opened, or it isn't a video" if sources.is_link(what) else
                                    "This disc can't be played" if sources.is_disc(what) else "Cannot play this file", 4)
            self.movie.fade_in()
            self.statusBar().showMessage(msg, 10000)

    def _on_vparams(self):
        v = self.viewer
        vp = v.vparams
        parts = []
        if vp.get("w"):
            parts.append(f"{vp.get('w')}×{vp.get('h')}")
            if vp.get("pixelformat"):
                parts.append(str(vp.get("pixelformat")))
        if v.fps:
            parts.append(f"{v.fps:.3f} fps")
        if v.hwdec_current and v.hwdec_current != "no":
            parts.append(f"GPU decode: {v.hwdec_current}")
        elif v.has_video:
            parts.append("CPU decode")
        self.lbl_media.setText("   ·   ".join(parts))
        self._on_view_changed()
        if self.mode == "source":
            self._update_time_label(v.time_pos, v.duration)

    def _on_view_changed(self):
        v = self.viewer
        self.transport.lbl_zoom.setText("Fit" if v.is_fit() else f"{v.zoom_percent():.0f}%")

    def _update_title_badge(self):
        if self.mode == "timeline":
            self.viewer.overlay.title = f"TIMELINE  ·  {len(self.tl.clips)} clips"
        elif self.source_path and self.act_editor.isChecked():
            self.viewer.overlay.title = f"SOURCE  ·  {sources.full_name(self.source_path)}"
        else:
            self.viewer.overlay.title = ""
        self.viewer.overlay.update()
        self.tlpanel.btn_view.setChecked(self.mode == "timeline")

    # ================================================================ transport
    def toggle_play(self):
        v = self.viewer
        if not v.has_file:
            if self.mode == "timeline" and self.tl.clips:
                self._reload_timeline()
            elif not self.source_path:
                self.open_dialog()
            return
        if self.reverse or self.shuttle != 1.0:
            self._reset_shuttle()
            v.set_paused(True)
            return
        if self.movie.active:
            self.movie.wake()
            self.movie.pulse("play" if v.paused else "pause")
        v.toggle_pause()

    def step(self, n: int):
        self._reset_shuttle()
        v = self.viewer
        if v.duration and n > 0 and v.time_pos >= v.duration - 1e-3 and self.mode == "source":
            return
        v.frame_step(n)
        fps = self.fps()
        pos, _ = self._display_pos_dur()
        self.viewer.overlay.osd(f"Frame {frame_of(pos, fps) + n:,}", 0.6)

    def jump(self, dt: float):
        pos, dur = self._display_pos_dur()
        if dt < 0:
            self._smart_subs_back(pos)
        self._seek_display(max(0.0, min(dur, pos + dt)))

    def go_start(self):
        self._seek_display(0.0)

    def go_end(self):
        _, dur = self._display_pos_dur()
        self._seek_display(dur)

    def up_down(self, d: int):
        fw = QApplication.focusWidget()
        if isinstance(fw, QAbstractSpinBox):  # let number boxes keep their arrow keys
            fw.stepBy(-d)
            return
        if self.mode == "timeline":
            pos, _ = self._display_pos_dur()
            pts = self.tl.edit_points()
            if d > 0:
                nxt = [p for p in pts if p > pos + 1e-3]
                if nxt:
                    self._seek_display(nxt[0])
            else:
                prv = [p for p in pts if p < pos - 1e-3]
                if prv:
                    self._seek_display(prv[-1])
        else:
            self.transport.vol.setValue(int(self.base_volume - d * 5))
            if self.movie.active:
                self.movie.pulse(f"{int(self.base_volume)}%")

    def _seek_display(self, t: float, exact: bool = True):
        if self.mode == "timeline":
            t = max(0.0, min(t, self.tl.duration))
            self.tlv.set_playhead(t)
            edl_t, floor = self.tl.timeline_to_edl_seek(t)
            self.viewer.seek(edl_t, exact, floor)
        else:
            self.viewer.seek(t, exact)

    def _on_seekbar(self, t: float, final: bool):
        self._seek_display(t)

    def _scrub_start(self):
        self._resume_after_scrub = not self.viewer.paused
        if self._resume_after_scrub:
            self.viewer.set_paused(True)

    def _scrub_end(self):
        if self._resume_after_scrub:
            self.viewer.set_paused(False)
        self._resume_after_scrub = False

    def _on_speed(self, factor: float):
        self.global_speed = factor
        self._apply_speed()
        self._movie_sync()
        self.viewer.overlay.osd(f"Speed {factor * 100:g} %", 0.8)

    def nudge_speed(self, pct: float):
        self.transport.speed.setValue(max(1.0, min(10000.0, self.transport.speed.value() + pct)))

    def _focus_speed(self):
        self.transport.speed.setFocus()
        self.transport.speed.selectAll()

    def _toggle_pitch(self):
        self.viewer.set_prop("audio-pitch-correction", "yes" if self.act_pitch.isChecked() else "no")

    def _apply_speed(self):
        s = self.global_speed * self.shuttle
        if self.mode == "timeline" and 0 <= self.cur_seg < len(self.tl.clips):
            s *= self.tl.clips[self.cur_seg].speed
        self.viewer.set_speed(s)

    def shuttle_forward(self):
        v = self.viewer
        if self.reverse:
            self.reverse = False
            v.set_prop("play-direction", "forward")
            self.shuttle = 1.0
        elif not v.paused:
            self.shuttle = min(8.0, self.shuttle * 2)
        else:
            self.shuttle = 1.0
        self._apply_speed()
        v.set_paused(False)
        self.viewer.overlay.osd(f"▶ {self.shuttle:g}×", 0.7)

    def shuttle_reverse(self):
        v = self.viewer
        if not v.has_file:
            return
        if not self.reverse:
            self.reverse = True
            self.shuttle = 1.0
            v.set_prop("play-direction", "backward")
            self._reverse_from = v.time_pos
            QTimer.singleShot(2500, self._reverse_watchdog)
        else:
            self.shuttle = min(8.0, self.shuttle * 2)
        self._apply_speed()
        v.set_paused(False)
        self.viewer.overlay.osd(f"◀ {self.shuttle:g}×", 0.7)

    def _reverse_watchdog(self):
        # very long-GOP files (e.g. some 4K HEVC) can't be decoded backwards within mpv's buffer
        if self.reverse and not self.viewer.paused and abs(self.viewer.time_pos - self._reverse_from) < 1e-3:
            self._reset_shuttle()
            self.viewer.set_paused(True)
            self.viewer.overlay.osd("Reverse play not possible for this file — hold ← to step back", 2.5)

    def _reset_shuttle(self):
        if self.reverse:
            self.reverse = False
            self.viewer.set_prop("play-direction", "forward")
        if self.shuttle != 1.0:
            self.shuttle = 1.0
            self._apply_speed()

    def _on_volume(self, v: float):
        self.base_volume = v
        self.qs.setValue("volume", v)
        self._apply_audio()
        self._movie_sync()

    def _apply_audio(self):
        vol = self.base_volume
        if self.mode == "timeline" and 0 <= self.cur_seg < len(self.tl.clips):
            vol *= self.tl.clips[self.cur_seg].volume
        self.viewer.set_volume(min(200.0, vol) * self._sleep_gain)

    def _apply_segment(self, seg: int):
        """Apply the per-clip speed / volume / colour of timeline clip `seg` (or neutral for -1)."""
        self.cur_seg = seg
        c = self.tl.clips[seg] if self.mode == "timeline" and 0 <= seg < len(self.tl.clips) else None
        if c is not None:
            self.viewer.set_equalizer(c.brightness, c.contrast, c.saturation, c.gamma, c.hue)
        else:
            self.viewer.set_equalizer(*self.applier.equalizer())
        self._apply_speed()
        self._apply_audio()

    # ================================================================ marks / loop
    def _mark_key(self) -> str:
        return "__timeline__" if self.mode == "timeline" else (self.source_path or "")

    def mark_in(self):
        pos, _ = self._display_pos_dur()
        self._set_mark(0, pos)

    def mark_out(self):
        pos, _ = self._display_pos_dur()
        self._set_mark(1, pos)

    def _set_mark(self, which: int, value):
        key = self._mark_key()
        if not key:
            return
        mk = self.marks.setdefault(key, [None, None])
        mk[which] = value
        if mk[0] is not None and mk[1] is not None and mk[1] < mk[0]:
            mk[0], mk[1] = mk[1], mk[0]
        self._sync_marks()
        fps = self.fps()
        if value is not None:
            self.viewer.overlay.osd(f"{'In' if which == 0 else 'Out'}  {fmt_timecode(value, fps)}", 0.9)

    def _sync_marks(self):
        mk = self.marks.get(self._mark_key(), [None, None])
        self.transport.seek.mark_in, self.transport.seek.mark_out = mk
        self.transport.seek.update()
        self._set_loop(self.loop_on)

    def _set_loop(self, on: bool):
        self.loop_on = on
        for w in (self.transport.btn_loop, self.act_loop):
            w.blockSignals(True)
            w.setChecked(on)
            w.blockSignals(False)
        if not on:
            self.viewer.set_ab_loop(None, None)
            return
        a, b = self.marks.get(self._mark_key(), [None, None])
        _, dur = self._display_pos_dur()
        a = a or 0.0
        b = b if b is not None else dur
        if self.mode == "timeline":
            a, b = self.tl.timeline_to_edl(a), self.tl.timeline_to_edl(b)
        self.viewer.set_ab_loop(a, b)

    def _toggle_loop_action(self):
        self._set_loop(self.act_loop.isChecked())

    # ================================================================ view
    def _set_peep(self, on: bool):
        self.viewer.set_pixel_peep(on)
        for w in (self.transport.btn_peep, self.act_peep):
            w.blockSignals(True)
            w.setChecked(on)
            w.blockSignals(False)
        if on:
            self.viewer.overlay.osd("Pixel Peep on — pause to read RGB values", 1.4)

    def _toggle_peep_action(self):
        self._set_peep(self.act_peep.isChecked())

    def _toggle_grid(self):
        self.viewer.overlay.show_grid = self.act_grid.isChecked()
        self.viewer.overlay.update()

    def _set_info(self, on: bool):
        self.info_on = on
        for w in (self.transport.btn_info, self.act_info):
            w.blockSignals(True)
            w.setChecked(on)
            w.blockSignals(False)
        if on:
            self._refresh_info()
            self._info_timer.start()
        else:
            self._info_timer.stop()
            self.viewer.overlay.set_info("")

    def _toggle_info_action(self):
        self._set_info(self.act_info.isChecked())

    def _refresh_info(self):
        v = self.viewer
        if not v.has_file:
            self.viewer.overlay.set_info("No media loaded")
            return
        g = v.prop
        vp = v.vparams
        lines = [f"File       {sources.full_name(self.source_path) if self.mode == 'source' else 'Timeline (EDL)'}",
                 f"Container  {g('file-format', '?')}"]
        if vp.get("w"):
            lines += [
                f"Video      {g('video-codec', '?')}",
                f"Size       {vp.get('w')}×{vp.get('h')}   display {vp.get('dw')}×{vp.get('dh')}",
                f"Format     {vp.get('pixelformat', '?')}  ({vp.get('hw-pixelformat') or 'sw'})",
                f"Color      {vp.get('colormatrix', '?')} / {vp.get('primaries', '?')} / {vp.get('gamma', '?')}"
                f" / {vp.get('colorlevels', '?')}",
                f"Frame rate {v.fps:.3f} fps   (estimated {float(g('estimated-vf-fps', 0) or 0):.3f})",
                f"Decoder    {v.hwdec_current or 'software'}",
                f"Bitrate    {float(g('video-bitrate', 0) or 0) / 1e6:.2f} Mb/s",
                f"Dropped    {g('frame-drop-count', 0)} frames (decoder {g('decoder-frame-drop-count', 0)})",
                f"Zoom       {v.zoom_percent():.1f} %   scaler {g('scale', '?')}",
            ]
        ap = g("audio-params") or {}
        if ap:
            lines.append(f"Audio      {g('audio-codec-name', '?')}  {ap.get('samplerate', '?')} Hz  "
                         f"{ap.get('channel-count', '?')} ch  {ap.get('format', '')}")
        fps = self.fps()
        pos, dur = self._display_pos_dur()
        lines.append(f"Position   {fmt_timecode(pos, fps)}   frame {frame_of(pos, fps):,}")
        lines.append(f"Speed      {v.speed * 100:g} %")
        self.viewer.overlay.set_info("\n".join(lines))

    def toggle_time_format(self):
        self.show_frames = not self.show_frames
        self.qs.setValue("show_frames", self.show_frames)
        self.act_frames.blockSignals(True)
        self.act_frames.setChecked(self.show_frames)
        self.act_frames.blockSignals(False)
        pos, dur = self._display_pos_dur()
        self._update_time_label(pos, dur)

    def _set_quality(self, q: str):
        self.viewer.set_quality(q)
        self.qs.setValue("quality", q)
        self._tick("quality", q)

    def _set_hwdec(self, mode: str):
        self.viewer.set_hwdec(mode)
        self.qs.setValue("hwdec", mode)
        self._tick("hwdec", mode)

    def _tick(self, menu: str, key: str):
        """A choice made elsewhere, in the settings: the menu shows it too."""
        for k, a in self._chosen[menu].items():
            a.setChecked(k == key)

    def _toggle_click(self):
        self.viewer.click_to_pause = self.act_click.isChecked()
        self.qs.setValue("click_to_pause", self.viewer.click_to_pause)

    def _viewer_menu(self, gpos):
        m = QMenu(self)
        m.addAction("Open video…", self.open_dialog)
        m.addAction("Pause" if not self.viewer.paused else "Play", self.toggle_play)
        m.addSeparator()
        m.addAction(self.act_movie)
        if not self.movie.active:
            m.addAction("Mini player", self.toggle_mini)
            m.addAction("Screen saver", self.toggle_saver)
        m.addAction("Queue", self._movie_queue)
        if self.movie.active:
            m.addMenu(self.m_audio)
            m.addMenu(self.m_subs)
            m.addAction("Enhancements…", self._movie_enhance)
            m.addAction("Screen saver", self.toggle_saver)
            m.addAction("Full size" if self._mini.active else "Mini player", self.toggle_mini)
            if not self._mini.active:
                m.addAction("Fullscreen", self.toggle_fullscreen)
            self.movie.hold = True
            m.exec(gpos)
            self._movie_hold()
            return
        m.addSeparator()
        z = m.addMenu("Zoom")
        z.addAction("Fit", self.viewer.zoom_fit)
        for pct in (25, 50, 100, 200, 400, 800, 1600, 3200):
            z.addAction(f"{pct} %", lambda p=pct: self.viewer.zoom_percent_to(p))
        m.addMenu(self.m_audio)
        m.addMenu(self.m_subs)
        m.addSeparator()
        m.addAction(self.act_peep)
        m.addAction(self.act_info)
        m.addAction("Save frame as PNG", self.snapshot)
        m.addSeparator()
        if sources.is_file(self.source_path) and self.mode == "source":
            m.addAction("Append In→Out to timeline", self.append_source)
        m.addAction(self.act_editor)
        m.addAction("Fullscreen", self.toggle_fullscreen)
        m.exec(gpos)

    # ---- full screen, borderless unless exclusive was chosen
    def _fullscreen_kind(self) -> str:
        return fullscreen.EXCLUSIVE if not self._soft_full and self.qs.value("fullscreen/kind", "") == fullscreen.EXCLUSIVE else fullscreen.BORDERLESS

    def _set_fullscreen_kind(self, kind: str):
        on = self.isFullScreen()
        maxed = self._movie_restore[1] if self.movie.active else self._music_full if self._music_full is not None else (self._fs_restore or (False, False))[1]
        if on:
            self._exit_full(maxed)
        self.qs.setValue("fullscreen/kind", kind)
        self._tick("full", kind)
        if on:
            self._enter_full()

    def isFullScreen(self) -> bool:
        return self._borderless.active or super().isFullScreen()

    def _enter_full(self):
        if self._fullscreen_kind() == fullscreen.EXCLUSIVE:
            self.showFullScreen()
        else:
            self._borderless.enter()
        self.chrome.refresh()

    def _exit_full(self, maximized: bool):
        if self._borderless.active:
            self._borderless.leave(maximized)
        else:
            if QMainWindow.isFullScreen(self):      # exclusive: Qt gives the window its styles back as it leaves
                self.showNormal()
                self.chrome.refresh()
            if maximized:
                self.showMaximized()
            else:
                self.showNormal()
        self.chrome.refresh()

    def _window_state(self) -> str:
        """For the top row in place of the title bar: the mini player ("mini"), full screen ("full") or neither ("window")"""
        return "mini" if self._mini.active else "full" if self.isFullScreen() else "window"

    def nativeEvent(self, kind, message):
        bar = getattr(self, "taskbar", None)
        if bar is not None and bar.native(int(message)):
            return True, 0
        chrome = getattr(self, "chrome", None)
        if chrome is not None and chrome.framed:
            r = chrome.native(int(message))
            if r is not None:
                return True, r
        return super().nativeEvent(kind, message)

    def set_windows_title_bar(self, on: bool):
        self.chrome.set_windows_title_bar(on)

    def toggle_fullscreen(self):
        self.saver.left()
        if self._mini.active:
            self.toggle_mini()
            return
        if self.movie.active:  # movie mode works in a window too
            if self.isFullScreen():
                self._exit_full(self._movie_restore[1])
            else:
                self._enter_full()
            self.movie.refresh()
            self._update_dim()
            return
        if self.isFullScreen():
            self.leave_fullscreen()
            return
        self._fs_restore = (self.act_editor.isChecked(), self.isMaximized())
        self._set_editor_visible(False)
        self.tabs.hide()
        self.statusBar().hide()
        self._enter_full()
        self._fs_moved, self._fs_hidden_from = time.monotonic(), None
        self._fs_timer.start()
        self._say_full()
        self.film_corner.want(True)

    def leave_fullscreen(self):
        if self.upnext.active:  # Esc first puts away the "Up next" card
            self.upnext.cancel()
            return
        if self.tracks.isVisible() or self.qpanel.is_open or self.epanel.is_open:
            self.tracks.hide()
            self.qpanel.close_panel()
            self.epanel.close_panel()
            self._movie_hold()
            return
        if self._mini.active:
            self.toggle_mini()
            return
        if self.movie.active:
            self.leave_movie()
            return
        if self.isFullScreen():
            self._leave_full()

    def _leave_full(self):
        self._fs_timer.stop()
        self.transport.show()
        self.viewer.unsetCursor()
        self.tabs.show()
        self.statusBar().show()
        editor, maxed = self._fs_restore or (False, False)
        self._exit_full(maxed)
        self._set_editor_visible(editor)
        self._say_full()

    def _fs_autohide(self):
        """In full screen the bar goes when the mouse has been still, wherever it rests."""
        if not self.isFullScreen() or self.movie.active:
            self._fs_timer.stop()
            return
        now, at = time.monotonic(), self._pointer()
        if (at - self._fs_pos).manhattanLength() > 2:
            self._fs_pos, self._fs_moved = at, now
        f = QApplication.focusWidget()
        if (QApplication.mouseButtons() != Qt.NoButton or QApplication.activePopupWidget() is not None
                or f is not None and (self.transport.isAncestorOf(f) or self.film_corner.isAncestorOf(f))):  # being used
            self._fs_moved = now
        if not self.transport.isHidden() and now - self._fs_moved > self.movie.hide_after:
            self._fs_hide()

    def _fs_hide(self):
        self._fs_hidden_from = self._fs_pos = self._pointer()
        self.transport.hide()
        self.film_corner.want(False)
        self.viewer.setCursor(Qt.BlankCursor)

    def _on_bar_clicked(self):
        """A click on the empty space of the bar."""
        if self.isFullScreen() and not self.movie.active:
            self._fs_hide()

    def _on_mouse_activity(self):
        if self.isFullScreen() and not self.movie.active:
            at = self._pointer()
            if self.transport.isHidden():
                if self._fs_hidden_from is not None and (at - self._fs_hidden_from).manhattanLength() < 16:
                    return  # hiding the bar moved the picture under the mouse, not the mouse
                self.transport.show()
                self.viewer.unsetCursor()
            self.film_corner.want(self.pages.currentIndex() == 1)
            self._fs_hidden_from, self._fs_pos, self._fs_moved = None, at, time.monotonic()
            if not self._fs_timer.isActive():
                self._fs_timer.start()

    # ================================================================ movie mode
    def _nice_title(self) -> str:
        stem = sources.title(self.source_path) if self.source_path else ""
        if not sources.is_file(self.source_path):
            return stem
        return stem if " " in stem else re.sub(r"[._]+", " ", stem).strip() or stem

    def toggle_movie(self):
        self.leave_movie() if self.movie.active else self.enter_movie()

    def _toggle_movie_always(self):
        self._set_movie_always(self.act_movie_always.isChecked())

    def _set_movie_always(self, on: bool):
        self.qs.setValue("movie/always", on)
        self.act_movie_always.setChecked(on)
        self.browser.btn_movie.setChecked(on)

    def _open_from_browser(self, path: str, start: float | None = None, movie: bool = False):
        self.open_file(path, start=start, playlist=self.browser.listed())
        if movie or self.act_movie_always.isChecked():
            self.enter_movie()

    def enter_movie(self, *_, mini: bool = False):
        self.act_movie.setChecked(self.movie.active)
        if self.movie.active:
            return
        if not self.source_path:
            self.open_dialog()
            if not self.source_path:
                return
        self.saver.left()
        if self.pages.currentIndex() != 1:
            self.show_player()
        if self.mode == "timeline":
            self._enter_source_mode()
        full = self.isFullScreen()
        editor, maxed = (self._fs_restore or (False, False)) if full else (self.act_editor.isChecked(), self.isMaximized())
        self._movie_restore = (editor, maxed, full)
        self._fs_timer.stop()
        self._reset_shuttle()
        self._set_peep(False)
        self._set_info(False)
        self.viewer.zoom_fit()
        self.viewer.unsetCursor()
        self.viewer.overlay.quiet = True
        self._set_editor_visible(False)
        for w in (self.tabs, self.statusBar(), self.transport):
            w.hide()
        self.act_movie.setChecked(True)
        self.film_corner.want(False)
        self.movie.enter()
        self._movie_sync()
        if self._loaded == self.source_path:
            self.movie.show_card(self._nice_title(), f"{length_text(self.viewer.duration)}" if self.viewer.duration else "")
        for w in (self.skip_button, self.stay_button, self.tracks, self.qpanel, self.epanel, self.upnext, self.still_card):
            w.raise_()
        if not full and not mini:
            self._enter_full()
        self._movie_hold()
        self._apply_enh()
        self._update_dim()
        self.viewer.setFocus()

    def leave_movie(self):
        if not self.movie.active:
            return
        editor, maxed, full = self._movie_restore
        if self._mini.active:
            self._set_mini_layout(False)
            self._mini.leave()
        self.movie.leave()
        self.tracks.hide()
        self.qpanel.close_panel()
        self.epanel.close_panel()
        self._movie_hold()
        self._after_black = ""
        self.viewer.overlay.quiet = False
        self.act_movie.setChecked(False)
        self.transport.show()
        self.upnext.lift = 18
        if full:  # it was full screen before
            self._fs_restore = (editor, maxed)
            if not self.isFullScreen():
                self._enter_full()
            self._fs_timer.start()
        else:
            for w in (self.tabs, self.statusBar()):
                w.show()
            if self.isFullScreen():
                self._exit_full(maxed)
            self._set_editor_visible(editor)
        self._say_full()
        self._apply_enh()
        self._update_dim()
        self._on_time(self.viewer.time_pos)
        self.viewer.setFocus()

    def _movie_sync(self):
        mv, v = self.movie, self.viewer
        mv.preview.set_video(self.source_path if self.mode == "source" and sources.is_file(self.source_path) else "", v.duration)
        mv.title = self._nice_title()
        i = self.playq.index(self.source_path) if self.source_path else -1
        mv.subtitle = f"{i + 1} of {len(self.playq)} in the queue" if i >= 0 and len(self.playq) > 1 else ""
        mv.volume, mv.muted, mv.speed = int(self.base_volume), v.muted, self.global_speed
        mv.paused = v.paused
        mv.subs_on = self.transport.btn_cc.isChecked()
        mv.queued = len(self.playq)
        mv.ticks = list(self.transport.seek.ticks)
        if mv.active:
            mv.has_previous, mv.has_next = self._around()
        mv.set_time(v.time_pos, v.duration)
        mv.refresh()

    def _movie_hold(self):
        panel = next((p for p in (self.qpanel, self.epanel) if p.is_open), None)
        self.movie.hold = self.tracks.isVisible() or (panel is not None and self.movie.active)
        self.movie.inset = panel.width() if panel else 0
        for b in (self.skip_button, self.stay_button):
            b.inset = self.movie.inset
            b.lift = 190 if self.movie.active and not self._mini.active else 34
            if b.isVisible():
                b.place()
        self.movie.refresh()

    def _movie_click(self):
        if self.tracks.isVisible():
            self.tracks.hide()
            self._movie_hold()
            return
        self.toggle_play()

    def _movie_skip(self, sec: int):
        self.jump(sec)
        self.movie.wake()
        self.movie.pulse("forward" if sec > 0 else "back")

    def _arrow(self, d: int):
        self._movie_skip(self.movie.skip * d) if self.movie.active else self.step(d)

    def _movie_queue(self):
        self.tracks.hide()
        self.epanel.close_panel()
        self.qpanel.toggle()
        self._movie_hold()

    def _movie_enhance(self):
        if self._mini.active:
            return
        self.tracks.hide()
        self.qpanel.close_panel()
        if not self.epanel.is_open:
            self.epanel.set_devices(self.viewer.prop("audio-device-list") or [], self.enh["device"])
            self._on_sleep_changed()
        self.epanel.toggle()
        self._movie_hold()

    def _movie_chapters(self, at):
        m = QMenu(self)
        now = self.viewer.prop("chapter", -1)
        for i, c in enumerate(self.viewer.prop("chapter-list", []) or []):
            t = float(c.get("time") or 0)
            a = m.addAction(f"{length_text(t) if t >= 1 else '0:00'}    {(c.get('title') or f'Chapter {i + 1}').replace('&', '&&')}")
            a.setCheckable(True)
            a.setChecked(i == now)
            a.triggered.connect(lambda _=False, t=t: self._seek_display(t))
        self.movie.hold = True
        m.exec(QPoint(at.x() - m.sizeHint().width() // 2, at.y() - m.sizeHint().height() - 34))
        self._movie_hold()

    def _digit(self, n: int):
        if self.movie.active:
            self._seek_display(self.viewer.duration * n / 10)
            self.movie.wake()
        elif n == 0:
            self.viewer.zoom_fit()
        elif n in (1, 2, 4, 8):
            self.viewer.zoom_percent_to(n * 100)

    # ---- mini player
    def toggle_mini(self):
        if self._mini.active:
            self._set_mini_layout(False)  # first: Qt grows the window to fit, then its old place is restored
            self._mini.leave()
            if self.movie.active and not self._mini_was_movie:
                self.leave_movie()
                if self._mini_was_full:
                    self.toggle_fullscreen()
            elif self._mini_was_full and self.movie.active:
                self._enter_full()
            self._update_dim()
            return
        if not self.source_path:
            return
        if self.pages.currentIndex() != 1:
            self.show_player()
        self._mini_was_movie = self.movie.active
        self._mini_was_full = self.isFullScreen()
        if self._mini_was_full and self.movie.active:
            self._exit_full(self._movie_restore[1])
        elif self._mini_was_full:
            self._leave_full()
        if not self.movie.active:
            self.enter_movie(mini=True)
        self._set_mini_layout(True)
        dw, dh, *_ = self.viewer._display_dims()
        ratio = dw / dh if dw > 0 and dh > 0 else 16 / 9
        area = (self.screen()).availableGeometry()
        width = min(480, area.width() // 3) if ratio >= 1 else int(min(480, area.height() // 2) * ratio)
        self._mini.enter(width, max(180, int(width / ratio)))
        self._update_dim()

    def _set_mini_layout(self, on: bool):
        p = QSizePolicy.Ignored if on else QSizePolicy.Preferred
        self.browser.setSizePolicy(p, p)  # the hidden media browser would keep the window from getting this small
        self.pages.updateGeometry()
        for lay in (self.centralWidget().layout(), self.layout()):
            lay.invalidate()
            lay.activate()
        self.movie.compact = on
        for panel in (self.qpanel, self.epanel):
            panel.close_panel()
        self.tracks.hide()
        self._movie_hold()
        self.movie.refresh()

    def _on_paused_outside(self, paused: bool):
        self.still.reset()
        if not paused and self.pages.currentIndex() != 1:
            self.show_player(resume=False)

    # ================================================================ Windows' media controls
    def _media_touch(self, *_):
        if not self._media_timer.isActive() and not self._closing:
            self._media_timer.start()

    def _now_changed(self):
        self._media_update()
        self._taskbar_update()

    def _now_playing(self):
        """What plays, for the taskbar: (music, moving, position, length, a song or video before, one after), or None"""
        if self._music_first and self._music is not None and self._music.player.now() is not None:
            pl = self._music.player
            return True, pl.playing and not pl.paused, pl.pos, pl.duration, True, pl.queue.following(False) >= 0
        v = self.viewer
        if not v.has_file:
            return None
        source = self.mode == "source"
        moving = not v.paused and not v.eof and not (source and self._broken == self.source_path)
        before, after = self._around() if source and not self.act_editor.isChecked() else (False, False)
        pos, dur = self._display_pos_dur()
        return False, moving, pos, dur, before, after

    def _taskbar_update(self):
        if self._closing:
            self._taskbar_tick.stop()
            return
        now = self._now_playing()
        self.taskbar.show(now)
        tick = now is not None and now[1] and self.taskbar.ticking()
        if tick != self._taskbar_tick.isActive():
            self._taskbar_tick.start() if tick else self._taskbar_tick.stop()

    def _on_taskbar_button(self, what: str):
        if what == "play":
            now = self._now_playing()
            what = "pause" if now is not None and now[1] else "play"
        self._on_media_key(what)

    def set_taskbar(self, key: str, on: bool):
        """One of the taskbar's switches (taskbar.KEY_*)"""
        self.qs.setValue(key, bool(on))
        if key == taskbar.KEY_JUMP:
            self.taskbar.recent_changed()
        else:
            self._taskbar_update()

    def set_taskbar_count(self, n: int):
        self.qs.setValue(taskbar.KEY_COUNT, max(taskbar.COUNTS[0], min(taskbar.COUNTS[1], int(n))))
        self.taskbar.recent_changed()

    def open_jump(self, files: list[str], playlist: int = 0):
        """An item of the taskbar's list was clicked: a recent video, or a music playlist"""
        if playlist:
            self.show_music()
            if self._music is not None:
                self._music._play_playlist(playlist)
        elif files:
            self.open_given(files)

    def _media_update(self):
        mk, v = self.media_keys, self.viewer
        if self._closing:
            return
        if not self.enh["media_controls"]:
            self._media_tick.stop()
            mk.stop()
            return
        if self._music_first and self._music is not None and self._music.player.now() is not None:
            pl, r = self._music.player, self._music.player.now()
            moving = pl.playing and not pl.paused
            if moving != self._media_tick.isActive():
                self._media_tick.start() if moving else self._media_tick.stop()
            picture = paths.data_dir() / "music-covers" / "small" / f"{r.cover}.jpg" if r.cover and r.cover != "-" else None
            shown = (r.path, r.sub, str(picture), picture is not None and picture.exists())
            if shown != self._media_shown:
                self._media_shown = shown
                try:
                    data = picture.read_bytes() if shown[3] else b""
                except OSError:
                    data = b""
                mk.describe(self._music.title(), music=True, picture=data)
            mk.show(PLAYING if moving else PAUSED, pl.pos, pl.duration, pl.speed, pl.queue.following(False) >= 0, True)
            return
        if not v.has_file:
            self._media_tick.stop()
            self._media_shown = ()
            mk.hide()
            return
        source = self.mode == "source"
        moving = not v.paused and not v.eof and not (source and self._broken == self.source_path)
        if moving != self._media_tick.isActive():
            self._media_tick.start() if moving else self._media_tick.stop()
        picture = None
        if source and self.source_path:
            picture = next((f for f in (thumbnail_file(self.source_path, n) for n in (THUMB_WIDTH, 192)) if f.exists()), None)
        music = source and self._loaded == self.source_path and self._audio_only()
        shown = (self.source_path if source else "", music, str(picture))
        if shown != self._media_shown:
            self._media_shown = shown
            try:
                data = picture.read_bytes() if picture is not None else b""
            except OSError:
                data = b""
            mk.describe(self._nice_title() if source else "Timeline", music=music, picture=data)
        before, after = self._around() if source and not self.act_editor.isChecked() else (False, False)
        pos, dur = self._display_pos_dur()
        mk.show(PLAYING if moving else PAUSED, pos, dur, v.speed, after, before)

    def _on_media_key(self, what: str):
        v = self.viewer
        if self._closing:
            return
        self.still.reset()
        if what == "show":
            if self.tray.in_tray:
                self.tray.show_window()
                return
            if self.isMinimized():
                self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
            if self._music is not None and self._music.mini is not None and self._music.mini.isVisible():
                self._music_mini()
                return
            self.raise_()
            self.activateWindow()
        elif self._music_first and self._music is not None and self._music.player.now() is not None:
            pl = self._music.player
            {"play": lambda: pl.set_paused(False), "pause": lambda: pl.set_paused(True), "stop": lambda: pl.set_paused(True), "next": pl.next,
             "previous": pl.previous, "forward": lambda: pl.jump(10), "rewind": lambda: pl.jump(-10)}.get(what, lambda: None)()
            self._media_touch()
        elif what in ("next", "previous"):
            if QApplication.activeModalWidget() is None and self.mode == "source" and not self.act_editor.isChecked():
                self.step_video(1 if what == "next" else -1)
        elif not v.has_file:
            return
        elif what == "play":
            if self.upnext.active:
                self.upnext.btn_play.click()
                return
            if not self.still_card.isHidden():
                self.still_card.yes.click()
                return
            if self.pages.currentIndex() != 1:
                if QApplication.activeModalWidget() is not None:
                    return
                self.show_player(resume=False)
            self._reset_shuttle()
            if self.movie.active and v.paused:
                self.movie.wake()
                self.movie.pulse("play")
            v.set_paused(False)
        elif what in ("pause", "stop"):
            self._reset_shuttle()
            if self.movie.active and not v.paused:
                self.movie.wake()
                self.movie.pulse("pause")
            v.set_paused(True)
            if what == "stop":  # the place is kept; the video stays where it is
                self._save_position()
                self._place_timer.start()
        elif what in ("forward", "rewind"):
            self.jump(self.movie.skip if what == "forward" else -self.movie.skip)
        self._media_touch()

    def _on_media_seek(self, t: float):
        if self._music_first and self._music is not None and self._music.player.now() is not None:
            if not self._closing:
                self._music.player.seek(max(0.0, t))
            return
        if self.viewer.has_file and not self._closing:
            self.still.reset()
            self._seek_display(max(0.0, min(self._display_pos_dur()[1], t)))

    # ================================================================ accessibility
    def show_access(self, page: str = "Seeing"):
        """The accessibility pages are part of the settings."""
        self.show_settings(page)

    def show_settings(self, page: str = ""):
        d = self._settings_dialog
        if d is None:
            from .settings_dialog import SettingsDialog
            d = self._settings_dialog = SettingsDialog(self)
            d.restartRequested.connect(self._restart)
            d.testVoice.connect(lambda: self.speaker.say("Subtitles will be read like this.", "", self.access["speak_rate"],
                                                         self.access["speak_volume"]))
        if page:
            d.show_page(page)
        d.refresh()
        d.show()
        d.raise_()
        d.activateWindow()

    def show_equalizer(self):
        d = self._eq_dialog
        if d is None:
            d = self._eq_dialog = EqualizerDialog(self.eq, self)
        d.set_passthrough(bool(self.enh["passthrough"]))
        d.show()
        d.raise_()
        d.activateWindow()

    # ---- the screen saver
    def _saver_state(self) -> str:
        v, app = self.viewer, QApplication.instance()
        if (self._closing or self._updating or self._mini.active or self._slept or self.act_editor.isChecked() or self.mode != "source"
                or app.activeModalWidget() is not None or app.activePopupWidget() is not None
                or any(d is not None and d.isVisible() for d in (self._eq_dialog, self._settings_dialog, self._update_dialog, self._default_dialog))):
            return ""
        player = self.pages.currentIndex() == 1
        if self._music_playing() and not (player and v.has_file and not v.paused and not v.eof):
            return "music"
        if player and v.has_file and not v.paused and not v.eof:
            return "music" if self._audio_only() else "playing"
        if player and self.source_path and not v.has_file and self._broken != self.source_path:
            return "opening"
        if self.upnext.active or not self.still_card.isHidden():
            return "idle"
        if self._after_black:
            return ""
        over = not v.has_file or v.eof
        if self.movie.active:
            if self.tracks.isVisible() or self.qpanel.is_open or self.epanel.is_open:
                return "idle"
            return "over" if over else "paused"
        return "idle" if over or not player else "paused"

    def toggle_saver(self):
        """Whenever it's wanted. A film waits meanwhile, music goes on."""
        if self.saver.showing:
            self.saver.end()
            return
        if self._saver_soon.isActive():
            return
        v = self.viewer
        self._saver_paused = None
        if v.has_file and not v.paused and not v.eof and not self._audio_only():
            self._saver_paused = (self.mode, self.source_path)
            v.set_paused(True)
        self._saver_soon.start()

    def _saver_now(self):
        self.saver.begin(True)
        if not self.saver.showing:
            self._saver_woken()

    _saver_full: tuple | None = None      # the screen saver has made the window fill the screen
    _soft_full = False

    def _saver_fill(self):
        if self._saver_full is None and not self.isFullScreen():
            self._saver_full = (self.isMaximized(),)
            self._soft_full = True          # never the kind that makes a monitor go black
            try:
                self._enter_full()
            finally:
                self._soft_full = False

    def _saver_unfill(self):
        if self._saver_full is not None:
            maxed, self._saver_full = self._saver_full[0], None
            if self.isFullScreen():
                self._exit_full(maxed)

    def _saver_stage(self, asked: bool):
        """The Stage is a screen saver already: only its controls are in front of it."""
        p = self._music
        if p is None or self.pages.currentIndex() != 2 or not p.isVisible():
            return None
        v = p.stack.currentWidget()
        name = type(v).__name__
        if name not in ("StageLook", "NowStage") or v.scene._scene is None:
            return None
        if not asked and name == "NowStage" and v.lyrics.isVisibleTo(v.scene) and p.player.lyrics.lines and self._music_playing():
            return None         # they are being read
        from .music.bare import Bare
        return Bare(self, p, v)

    def _saver_woken(self):
        what, self._saver_paused = self._saver_paused, None
        v = self.viewer
        if what == (self.mode, self.source_path) and v.has_file and v.paused and not v.eof and not self._closing:
            v.set_paused(False)

    def _saver_picture(self) -> QPixmap:
        """What the window shows, without the screen saver."""
        dpr = self.devicePixelRatioF()
        pm = QPixmap(self.size() * dpr)
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.black)
        p = QPainter(pm)
        for c in self.children():
            if isinstance(c, QWidget) and not c.isWindow() and not c.isHidden() and c is not self.saver.saver:
                p.drawPixmap(c.pos(), c.grab())
        p.end()
        return pm

    def _saver_watched(self) -> list[float]:
        """How much of each video was watched lately, 0 to 1 for nothing to two hours."""
        last = sorted(self.positions.items.values(), key=lambda x: -x.when)[:60]
        return [max(.12, min(1.0, (x.duration if x.done else x.pos) / 7200)) for x in last]

    def _fill_saver_menu(self, m: QMenu):
        s = self.saver
        self._empty_menu(m)
        a = m.addAction("Start by itself when nothing plays")
        a.setCheckable(True)
        a.setChecked(s.on)
        a.triggered.connect(lambda on: s.set("on", on))
        w = m.addMenu("Start after")
        w.setEnabled(s.on)
        group = QActionGroup(w)
        for minutes in saver.WAITS:
            a = w.addAction("30 seconds" if minutes < 1 else "1 minute" if minutes == 1 else f"{minutes:.0f} minutes")
            a.setCheckable(True)
            a.setChecked(s.wait == minutes)
            a.setActionGroup(group)
            a.triggered.connect(lambda _=False, x=float(minutes): s.set("wait", x))
        a = m.addAction(f"Also after {saver.PAUSED_WAIT:.0f} minutes of pause")
        a.setCheckable(True)
        a.setChecked(s.paused)
        a.setEnabled(s.on)
        a.triggered.connect(lambda on: s.set("paused", on))
        a = m.addAction("Fill the whole screen")
        a.setCheckable(True)
        a.setChecked(s.fill)
        a.triggered.connect(lambda on: s.set("fill", on))

    def _fill_intro_menu(self, m: QMenu):
        self._empty_menu(m)
        group = QActionGroup(m)
        for kind, label in (("short", "Short: the title"), ("long", "Long: the title and the world behind it"), ("off", "Off")):
            a = m.addAction(label)
            a.setCheckable(True)
            a.setChecked(self.saver.intro_kind == kind)
            a.setActionGroup(group)
            a.triggered.connect(lambda _=False, k=kind: self.saver.set_intro(k))
        m.addSeparator()
        m.addAction("Show it now", self._show_intro)

    def _show_intro(self):
        kind, self.saver.intro_kind = self.saver.intro_kind, self.saver.intro_kind if self.saver.intro_kind != "off" else "short"
        self.saver.intro()
        self.saver.intro_kind = kind

    # ---- above the other windows
    def set_theme(self, kind: str):
        """Dark, Graphite, Midnight, Light or the same as Windows (theme.LOOKS)"""
        self.qs.setValue(theme.KEY, kind)
        self._tick("theme", kind)
        self._apply_look()

    def _apply_look(self, *_):
        """The look wanted, with high contrast over it: as it's chosen, and as Windows changes between light and dark"""
        if theme.set_look(QApplication.instance(), theme.look_wanted(self.qs), self.access.high_contrast):
            for i, name in enumerate(("library", "video", "note")):
                if i < self.tabs.count():
                    self.tabs.setTabIcon(i, theme.glyph_icon(name))
            self._menu_icons()
            self._set_update_badge(self._update_info)

    def _on_colour_scheme(self, *_):
        if theme.wanted(self.qs) == "system":
            self._apply_look()

    def _set_on_top(self, kind: str):
        self.qs.setValue("view/on_top", kind)
        self._tick("on_top", kind)
        self._apply_on_top()

    def _apply_on_top(self, *_):
        if self._mini.active or self._closing or not self.isVisible():
            return  # the mini player is always on top
        v, kind = self.viewer, self.qs.value("view/on_top", "off")
        playing = v.has_file and not v.paused and not v.eof and self.pages.currentIndex() == 1
        fullscreen.set_topmost(int(self.winId()), not self.isFullScreen() and (kind == "always" or (kind == "playing" and playing)))

    def back_up(self):
        f, _ = QFileDialog.getSaveFileName(self, "Back up settings", os.path.join(
            str(Path.home() / "Documents"), f"Lyrelight settings {time.strftime('%Y-%m-%d')}.lyresettings"), "Lyrelight settings (*.lyresettings)")
        if not f:
            return
        if not f.lower().endswith(".lyresettings"):
            f += ".lyresettings"
        self._save_position()
        try:
            backup.write(f, backup.collect(self.qs, self.positions, self.lists, self.playq.items))
            self.statusBar().showMessage(f"Settings saved to {f}", 8000)
        except OSError as e:
            QMessageBox.warning(self, "Back up settings", f"The settings couldn't be saved.\n\n{e.strerror or e}")

    def restore(self):
        f, _ = QFileDialog.getOpenFileName(self, "Restore settings", str(Path.home() / "Documents"),
                                           "Lyrelight settings (*.lyresettings *.egsettings);;All files (*.*)")
        if not f:
            return
        try:
            b = backup.read(f)
        except backup.BackupError as e:
            QMessageBox.information(self, "Restore settings", str(e))
            return
        dlg = RestoreDialog(b, self)
        if dlg.exec() != QDialog.Accepted or not dlg.what() or not self._maybe_save():
            return
        self._save_position()
        backup.apply(b, self.qs, self.positions, self.lists, self.playq, dlg.what())
        self.dirty = False
        self._restart()

    def _restart(self):
        """Starts the player anew, with the video that's open."""
        args = [self.source_path] if self.source_path and not sources.is_disc(self.source_path) and self.mode == "source" and self.pages.currentIndex() == 1 else []
        if not getattr(sys, "frozen", False):
            args.insert(0, os.path.abspath(sys.argv[0]))
        for d in (self._settings_dialog, self._eq_dialog):
            if d is not None:
                d.close()
        if self.close():
            QProcess.startDetached(sys.executable, args)

    def _apply_access(self):
        a = self.access
        self.movie.hide_after = access.HIDE_AFTER.get(a["hide"], 2.0)
        self.movie.skip = int(a["skip"])
        self.upnext.patience = a["patience"] if a["patience"] in ("normal", "long", "wait") else "normal"
        self.viewer.overlay.patience = 1.0 if a["patience"] == "normal" else 2.5
        self.single_keys.set(self.actions(), a["single_keys"])
        self._apply_look()
        self.applier.apply_captions()
        self.viewer.set_flash_guard(a["flash"])
        self._apply_enh()
        self.movie.refresh()

    def _on_access_changed(self, key: str):
        self._apply_access()
        if key in ("described", "sdh", "subs_always", "speak", "*"):
            self._prefer_tracks()
        if not self.access["speak"]:
            self.speaker.stop()

    def _prefer_tracks(self):
        """Described sound and the right captions, if they're wished for."""
        v, a = self.viewer, self.access
        if self.mode != "source" or not self._loaded:
            return
        sound = v.tracks("audio")
        lang = next((t.get("lang") or "" for t in sound if t.get("selected")), "")
        if a["described"]:
            t = access.described_track(sound)
            if t is not None and not t.get("selected"):
                v.set_prop("aid", str(t["id"]))
                v.overlay.osd("Audio description", 2)
        subs = v.tracks("sub")
        now = next((t for t in subs if t.get("selected")), None)
        if a["subs_always"] or a["speak"] or (a["sdh"] and now is not None):
            t = access.caption_track(subs, a["sdh"], (now or {}).get("lang") or lang)
            if t is not None and not t.get("selected"):
                v.set_prop("sid", str(t["id"]))
            if t is not None and (a["subs_always"] or a["speak"]):
                v.set_prop("sub-visibility", "yes")

    def _on_sub_text(self, text: str):
        a = self.access
        if not a["speak"] or self.viewer.paused or not text.strip():
            return
        lang = next((t.get("lang") or "" for t in self.viewer.tracks("sub") if t.get("selected")), "")
        self.speaker.say(text, lang, a["speak_rate"], a["speak_volume"])

    def _tab(self):
        """In the editor, Tab on the video switches between source and timeline; everywhere else it goes to the next control."""
        f = QApplication.focusWidget()
        if (self.act_editor.isChecked() or self.mode == "timeline") and (f is None or f in (self.viewer, self.tlv, self)):
            self.toggle_view_mode()
        else:
            self.focusNextPrevChild(True)

    def _next_area(self, step: int):
        """F6: from one part of the window to the next."""
        if self.pages.currentIndex() == 0:
            b = self.browser
            areas = [(self.tabs, self.tabs), (b.tree, b.tree), (b.search, b.search), (b.grid, b.grid)]
        elif self.movie.active:
            areas = [(self.viewer, None), (self.movie._spots["play"], self.movie)]
            areas += [(p._first(), p) for p in (self.qpanel, self.epanel) if p.is_open and p._first() is not None]
        else:
            areas = [(self.viewer, None), (self.transport.btn_play, self.transport), (self.tabs, self.tabs)]
            areas += [(p._first(), p) for p in (self.qpanel, self.epanel) if p.is_open and p._first() is not None]
            for zone in (self.pool, self.inspector, self.tlpanel):
                first = next((w for w in zone.findChildren(QWidget) if w.focusPolicy() & Qt.TabFocus and w.isVisible() and w.isEnabled()),
                             None)
                if zone.isVisible() and first is not None:
                    areas.append((first, zone))
        areas = [(w, zone) for w, zone in areas if w.isVisible() and w.isEnabled()]
        if not areas:
            return
        f = QApplication.focusWidget()
        here = next((i for i, (w, zone) in enumerate(areas) if f is not None and (f is w or (zone is not None and (
            f is zone or zone.isAncestorOf(f))))), -1 if step > 0 else 0)
        areas[(here + step) % len(areas)][0].setFocus(Qt.TabFocusReason)

    # ================================================================ enhancements
    def _enh_wanted(self) -> bool:
        return self.mode == "source" and (self.movie.active or (self.enh["everywhere"] and not self.act_editor.isChecked()))

    def _apply_enh(self):
        on = self._enh_wanted()
        self.applier.eq_wanted = not self.act_editor.isChecked() and self.mode == "source"
        self.applier.apply(on, self.screen().refreshRate() if self.screen() else 60.0)
        self.movie.enhanced = on and any(self.enh[k] != d for k, d in (
            ("night", "off"), ("voices", "off"), ("headphones", False), ("preset", "original"), ("fit", "whole"), ("glow", 0),
            ("motion", "off"), ("hdr", "auto")))
        self.movie.refresh()
        if on and self.enh["fit"] == "bars" and self._loaded:
            self._want_crop()

    def _on_enh_changed(self, key: str):
        if key in ("device", "passthrough", "deinterlace", "*"):
            self.applier.apply_general()
        if key in ("dim", "*"):
            self._update_dim(show=True)
        if key in ("remember_queue", "*"):
            self._save_queue()
        if key in ("media_controls", "*"):
            self._media_shown = ()
            self._media_update()
        if key in ("skip_intro", "skip_credits", "*"):
            self._look_for_segments()
        self._apply_enh()

    def _after_load(self, path: str):
        if path != self.source_path or self._loaded != path:
            return
        self._apply_enh()
        self._look_for_segments()

    def _want_crop(self):
        if not sources.is_file(self.source_path):
            return
        known = self.crops.known(self.source_path)
        if known is not None:
            self._on_crop(self.source_path, known)
            return
        vp = self.viewer.vparams
        self.crops.look(self.source_path, self.viewer.duration, int(vp.get("w") or 0), int(vp.get("h") or 0))

    def _on_crop(self, path: str, crop: str):
        if path == self.source_path and self.applier.crop != crop:
            self.applier.crop = crop
            self.applier.apply(self._enh_wanted())

    # ---- intros and credits
    def _look_for_segments(self):
        if self.mode != "source" or not self._loaded or (self.enh["skip_intro"] == "off" and self.enh["skip_credits"] == "off"):
            self.skipper.set([])
            return
        v = self.viewer
        segs = from_chapters(v.prop("chapter-list", []) or [], v.duration)
        self.skipper.set(segs)
        if not any(s.kind == "intro" for s in segs) and not self._audio_only() and sources.is_file(self.source_path):
            self.segfinder.look(self.source_path, v.duration)

    def _on_segments(self, path: str, segs: list):
        if path == self.source_path and segs:
            have = {s.kind for s in self.skipper.segments}
            self.skipper.set(self.skipper.segments + [s for s in segs if s.kind not in have])

    def _on_skip_offer(self, text: str):
        if text and not self._mini.active:
            self._movie_hold()
            self.skip_button.offer(text)
        else:
            self.skip_button.hide()

    def _on_skip(self, t: float, kind: str):
        v = self.viewer
        nxt = self._neighbour(1) if kind == "credits" and t > v.duration - 15 and self.access["patience"] != "wait" else None
        if nxt and (self.playq.following(self.source_path) or self.act_autoplay.isChecked()) and self.sleep.mode != -1:
            self.positions.mark(self.source_path, True)
            self._loaded = ""  # this video is finished; its position isn't kept
            self._advance(nxt)
            return
        self._seek_display(t)
        self.viewer.overlay.osd("Skipped the intro" if kind == "intro" else "Skipped the credits", 1.5)

    # ---- subtitles when they're needed
    def _subs_shown(self) -> bool:
        v = self.viewer
        return v.prop("sub-visibility") is not False and any(t.get("selected") for t in v.tracks("sub"))

    def _start_smart_subs(self, until: float | None):
        v = self.viewer
        if not self.enh["smart_subs"] or self.mode != "source" or self.act_editor.isChecked() or not v.tracks("sub"):
            return
        if self._smart_subs is not None:
            if until is not None and self._smart_subs[0] is not None:
                self._smart_subs = (max(until, self._smart_subs[0]), *self._smart_subs[1:])
            return
        if self._subs_shown():
            return
        sel = next((t["id"] for t in v.tracks("sub") if t.get("selected")), None)
        self._smart_subs = (until, sel, v.prop("sub-visibility"))
        if sel is None:
            v.set_prop("sid", str(v.tracks("sub")[0]["id"]))
        v.set_prop("sub-visibility", "yes")

    def _end_smart_subs(self):
        if self._smart_subs is None:
            return
        _, sel, vis = self._smart_subs
        self._smart_subs = None
        self.viewer.set_prop("sid", "no" if sel is None else str(sel))
        self.viewer.set_prop("sub-visibility", "no" if vis is False else "yes")

    def _smart_subs_back(self, pos: float):
        if self.movie.active or self.enh["everywhere"]:
            self._start_smart_subs(pos + 4.0)

    def _on_muted(self, muted: bool):
        if muted and (self.movie.active or self.enh["everywhere"]):
            self._start_smart_subs(None)
        elif not muted and self._smart_subs is not None and self._smart_subs[0] is None:
            self._end_smart_subs()

    # ---- sleep timer, still watching, other monitors, the queue between sessions
    def _on_sleep_changed(self):
        self.epanel.set_sleep(self.sleep.mode, self.sleep.left)
        left = self.sleep.left
        self.movie.sleep_text = (f"Sleep in {int(left // 60) + 1} min" if self.sleep.mode > 0
                                 else "Stops after this video" if self.sleep.mode == -1 else "")
        self.movie.refresh()
        if self.sleep.mode == 0:
            self.stay_button.hide()
        elif self.sleep.mode > 0:
            QTimer.singleShot(20000, lambda: self._on_sleep_changed() if self.sleep.mode > 0 else None)

    def _on_sleep_fading(self, gain: float):
        self._sleep_gain = gain
        self._apply_audio()

    def _on_sleep_done(self):
        self._slept = True
        if self._music_playing():
            self._music.player.set_paused(True)
        self.stay_button.hide()
        self.viewer.set_paused(True)
        self._sleep_gain = 1.0
        self._apply_audio()
        self._save_position()
        self.upnext.cancel()
        self.viewer.overlay.osd("Sleep timer: paused", 6)

    def _on_still(self, yes: bool):
        self.movie.still = False
        self.still.reset()
        path, self._still_next = self._still_next, ""
        if not yes:
            self.show_browser()
        elif path:
            self._advance(path)

    def _update_dim(self, show: bool = False):
        on = (self.movie.active and self.isFullScreen() and not self._mini.active and not self.isMinimized()
              and QApplication.applicationState() == Qt.ApplicationActive)
        self.dimmer.set(self.enh["dim"] / 100 if on else 0.0)
        self._apply_on_top()

    def _save_queue(self):
        self.qstore.save(self.playq.items if self.enh["remember_queue"] else [])

    def _movie_tracks(self, at):
        if self.tracks.isVisible():
            self.tracks.hide()
            self._movie_hold()
            return
        v, own = self.viewer, self._own_captions()
        cols = []
        for kind, prop in (("audio", "aid"), ("sub", "sid")):
            tracks = v.tracks(kind)
            off = not any(t.get("selected") for t in tracks) or (kind == "sub" and v.prop("sub-visibility") is False)

            def choose(value, prop=prop):
                self._choose_track(prop, value)
                self.tracks.hide()
                self._movie_hold()
            cols.append([("Off", off, lambda c=choose: c("no"))]
                        + [(self._track_label(t, own).replace("&&", "&"), bool(t.get("selected")) and not off,
                            lambda c=choose, i=t["id"]: c(str(i))) for t in tracks])
        self.tracks.btn_make.setVisible(captions.available() and self.captions.running is None)
        by_keyboard = self.movie.keyboard_at() == "tracks"
        self.tracks.fill(cols)
        self.tracks.popup(at)
        if by_keyboard:
            self.tracks.lists[1].setFocus(Qt.TabFocusReason)
        self._movie_hold()

    def _movie_captions(self):
        self.tracks.hide()
        self.movie.hold = True
        self.create_captions()
        self._movie_hold()

    def _movie_speed(self, at):
        m = QMenu(self)
        g = QActionGroup(m)
        for pct in (50, 75, 90, 100, 110, 125, 150, 175, 200):
            a = m.addAction("Normal" if pct == 100 else f"{pct / 100:g}×")
            a.setCheckable(True)
            a.setChecked(abs(self.global_speed * 100 - pct) < 0.5)
            a.triggered.connect(lambda _=False, p=pct: self.transport.speed.setValue(p))
            g.addAction(a)
        self.movie.hold = True
        m.exec(QPoint(at.x() - m.sizeHint().width() // 2, at.y() - m.sizeHint().height() - 34))
        self._movie_hold()

    # ---- the queue
    def queue_add(self, files: list[str], next_: bool = False):
        given, files = files, []
        for f in given:
            try:
                files += sources.read_playlist(f)[0] if sources.is_playlist(f) else [f]
            except sources.NotAPlaylist as e:
                files += [f] if str(e) == "stream" else []
        files = [f for f in self._expand(files) if not paths.is_subtitle_file(f) and not f.lower().endswith(".egproj")]
        if not files:
            return
        self.playq.add(files, after=self.source_path if next_ else None)
        n = len(self.playq)
        what = "Plays next" if next_ else "Added to the queue" if len(files) == 1 else f"Added {len(files)} videos to the queue"
        self.statusBar().showMessage(f"{what}   ·   {n} in the queue", 4000)
        if self.pages.currentIndex() == 1:
            self.viewer.overlay.osd(f"{what}  ·  {n} in the queue", 1.8)

    def queue_dialog(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Add to the queue", self.qs.value("last_dir", str(Path.home() / "Videos")),
                                                paths.media_file_filter(lists=True))
        if files:
            self.queue_add(files)

    def play_queue(self, files: list[str]):
        if files:
            self.playq.clear()
            self.playq.add(files)
        first = self.playq.following("") or next((f for f in self.playq.items if sources.exists(f)), None)
        if first:
            self.open_file(first)
            if self.act_movie_always.isChecked():
                self.enter_movie()

    def _play_queued(self, path: str):
        if not sources.exists(path):
            self.playq.remove([path])
        elif norm(path) != norm(self.source_path or "\\"):
            self._advance(path)

    def _advance(self, path: str):
        if self.movie.active:  # through black, like a cut between two films
            self._after_black = path
            self.movie.fade_to_black()
        else:
            self.open_file(path)

    def _movie_black(self):
        path, self._after_black = self._after_black, ""
        if path:
            self.open_file(path)
        QTimer.singleShot(5000 if path else 0, self.movie.fade_in)  # whatever happens, it doesn't stay black

    def _on_queue(self):
        self.qpanel.set_current(self.source_path)
        self.transport.set_queue(len(self.playq))
        self._queue_timer.start()
        self._movie_sync()
        self._media_touch()

    def toggle_editor(self):
        self._set_editor_visible(self.act_editor.isChecked())
        self.qs.setValue("editor", self.act_editor.isChecked())
        self._apply_enh()
        self._media_touch()

    def _set_editor_visible(self, on: bool):
        self.pool.setVisible(on)
        self.inspector.setVisible(on)
        self.tlpanel.setVisible(on)
        self.act_editor.blockSignals(True)
        self.act_editor.setChecked(on)
        self.act_editor.blockSignals(False)
        if on:
            self.tlpanel.refresh()
        self._update_title_badge()

    def snapshot(self):
        v = self.viewer
        if not v.has_video:
            v.overlay.osd("Nothing to capture")
            return
        pos, _ = self._display_pos_dur()
        fps = self.fps()
        stem = sources.file_stem(self.source_path) if self.mode == "source" and self.source_path else "timeline"
        name = f"{stem}_{fmt_timecode(pos, fps).replace(':', '-')}.png"
        out = Path(self._snapshot_dir()) / name
        v.screenshot(str(out))
        v.overlay.osd("Frame saved (lossless PNG)", 1.5)
        self.statusBar().showMessage(f"Saved {out}", 8000)

    def _snapshot_dir(self) -> str:
        pics = Path.home() / "Pictures"
        was = pics / "EG Player"  # its first name
        d = Path(self.qs.value("snapshot_dir", str(was if was.is_dir() else pics / "Lyrelight")))
        d.mkdir(parents=True, exist_ok=True)
        return str(d)

    # ================================================================ audio and subtitle tracks
    @staticmethod
    def _track_label(t: dict, own: tuple[str, ...] = ()) -> str:
        file = t.get("external-filename") or ""
        lang = t.get("lang") or ""
        mine = bool(file) and norm(file) in {norm(f) for f in own}
        code = QLocale.codeToLanguage(lang.split("-")[0]) if lang and lang != "und" else QLocale.AnyLanguage
        name = QLocale.languageToString(code) if code not in (QLocale.AnyLanguage, QLocale.C) else ""
        if mine:
            bits = [captions.TITLE, name]
        elif file:
            bits = [os.path.basename(file)]
        else:
            bits = [name, t.get("title") or ""]
        if t.get("type") == "audio":
            bits.append((t.get("codec") or "").upper())
            n = t.get("demux-channel-count") or 0
            bits.append({1: "mono", 2: "stereo", 6: "5.1", 8: "7.1"}.get(n, f"{n} channels" if n else ""))
        if t.get("forced"):
            bits.append("forced")
        return ("  ·  ".join(b for b in bits if b) or f"Track {t.get('id')}").replace("&", "&&")

    def _own_captions(self) -> tuple[str, ...]:
        """Files of this video's automatic captions: finished, and being made."""
        if not sources.is_file(self.source_path):
            return ()
        run = self.captions.running
        return (str(captions.srt_for(self.source_path)), *([run.live] if run is not None else []))

    def _fill_tracks(self, m: QMenu, kind: str, prop: str, off: str, own: tuple[str, ...] = ()):
        tracks = self.viewer.tracks(kind)
        hidden = kind == "sub" and self.viewer.prop("sub-visibility") is False
        g = QActionGroup(m)
        a = m.addAction(off)
        a.setCheckable(True)
        a.setChecked(hidden or not any(t.get("selected") for t in tracks))
        a.triggered.connect(lambda _=False: self._choose_track(prop, "no"))
        g.addAction(a)
        for t in tracks:
            a = m.addAction(self._track_label(t, own))
            a.setCheckable(True)
            a.setChecked(bool(t.get("selected")) and not hidden)
            a.triggered.connect(lambda _=False, i=t["id"]: self._choose_track(prop, str(i)))
            g.addAction(a)
        if not tracks:
            m.addAction("No subtitles in this video" if kind == "sub" else "No sound in this video").setEnabled(False)

    def _choose_track(self, prop: str, value: str):
        if prop == "sid" and value != "no":
            self.viewer.set_prop("sub-visibility", "yes")
        self.viewer.set_prop(prop, value)

    @staticmethod
    def _empty_menu(m: QMenu):
        m.clear()
        for old in (*m.findChildren(QMenu), *m.findChildren(QActionGroup)):
            old.deleteLater()

    def _fill_audio_menu(self):
        m = self.m_audio
        self._empty_menu(m)
        self._fill_tracks(m, "audio", "aid", "Off")
        m.addSeparator()
        m.addAction(self.act_aid)
        m.addAction(self.act_eq)
        t = m.addMenu("Timing")
        self._fill_timing(t, "audio-delay", self.act_adelay)

    def _fill_subs_menu(self):
        m = self.m_subs
        self._empty_menu(m)
        self._fill_tracks(m, "sub", "sid", "Off", self._own_captions())
        m.addSeparator()
        m.addAction(self.act_subs)
        m.addAction(self.act_sid)
        m.addAction(self.act_load_subs)
        m.addSeparator()
        run = self.captions.running
        if run is not None:
            m.addAction(f"Stop creating captions ({self._caption_progress:.0%})", self.captions.stop)
        else:
            m.addAction(self.act_make_caps)
        self.act_make_caps.setEnabled(self.mode == "source" and sources.is_file(self.source_path))
        self.act_auto_caps.setChecked(bool(self.qs.value("captions/auto", False, type=bool)))
        m.addAction(self.act_auto_caps)
        self.act_save_caps.setEnabled(bool(sources.is_file(self.source_path) and captions.finished_captions(self.source_path)))
        m.addAction(self.act_save_caps)
        m.addSeparator()
        m.addAction(self.act_caption_style)
        self._fill_timing(m.addMenu("Timing"), "sub-delay", self.act_sdelay)
        s = m.addMenu("Size")
        scale = self.access["sub_scale"] / 100
        g = QActionGroup(s)
        for pct in (60, 80, 100, 125, 150, 200):
            a = s.addAction(f"{pct} %")
            a.setCheckable(True)
            a.setChecked(abs(scale * 100 - pct) < 1)
            a.triggered.connect(lambda _=False, p=pct: self._set_sub_scale(p / 100))
            g.addAction(a)

    def _fill_timing(self, m: QMenu, prop: str, steps: list[QAction]):
        now = float(self.viewer.prop(prop, 0.0) or 0.0)
        m.addActions(steps)
        m.addAction("Set…", lambda: self._ask_delay(prop))
        a = m.addAction(f"Back to normal   ({now:+.1f} s now)" if abs(now) > 0.001 else "Back to normal",
                        lambda: self._shift(prop, None))
        a.setEnabled(abs(now) > 0.001)

    def _shift(self, prop: str, step: float | None):
        """Subtitles / sound earlier or later by `step` seconds; None: back to normal."""
        v = 0.0 if step is None else round(float(self.viewer.prop(prop, 0.0) or 0.0) + step, 3)
        self.viewer.set_prop(prop, f"{v:.3f}")
        what = "Subtitles" if prop == "sub-delay" else "Sound"
        self.viewer.overlay.osd(f"{what} {abs(v):.1f} s {'later' if v > 0 else 'earlier'}" if abs(v) > 0.001
                                else f"{what}: normal timing")

    def _ask_delay(self, prop: str):
        what = "subtitles" if prop == "sub-delay" else "sound"
        v, ok = QInputDialog.getDouble(self, "Timing", f"Show the {what} later by (seconds, negative = earlier):"
                                       if prop == "sub-delay" else "Play the sound later by (seconds, negative = earlier):",
                                       float(self.viewer.prop(prop, 0.0) or 0.0), -600, 600, 2)
        if ok:
            self.viewer.set_prop(prop, "0")
            self._shift(prop, v)

    def _set_sub_scale(self, scale: float):
        self.access.set("sub_scale", int(round(scale * 100)))

    def _cycle(self, prop: str):
        self.viewer.cmd("cycle", prop)
        kind = "audio" if prop == "aid" else "sub"
        t = next((t for t in self.viewer.tracks(kind) if t.get("selected")), None)
        label = self._track_label(t, self._own_captions()).replace("&&", "&") if t else "off"
        self.viewer.overlay.osd(f"{'Sound' if kind == 'audio' else 'Subtitles'}: {label}", 1.8)

    def toggle_subs(self):
        v = self.viewer
        if not v.has_file:
            return
        tracks = v.tracks("sub")
        if not tracks:
            v.overlay.osd("No subtitles  ·  Subtitles menu → Create captions", 2.5)
            return
        on = v.prop("sub-visibility") is not False and any(t.get("selected") for t in tracks)
        if on:
            v.set_prop("sub-visibility", "no")
        else:
            v.set_prop("sub-visibility", "yes")
            if not any(t.get("selected") for t in tracks):
                v.set_prop("sid", str(tracks[0]["id"]))
        v.overlay.osd("Subtitles off" if on else "Subtitles on")

    def _update_cc(self):
        v = self.viewer
        self.transport.set_subtitles(v.prop("sub-visibility") is not False
                                     and any(t.get("selected") for t in v.tracks("sub")))
        self._movie_sync()

    def load_subtitles(self):
        if self.mode != "source" or not self.source_path:
            self.viewer.overlay.osd("Open a video first")
            return
        exts = " ".join(f"*.{e}" for e in sorted(paths.SUB_EXTS))
        folder = os.path.dirname(self.source_path) if sources.is_file(self.source_path) else self.qs.value("last_dir", "")
        files, _ = QFileDialog.getOpenFileNames(self, "Load subtitles", folder,
                                                f"Subtitles ({exts});;All files (*.*)")
        if files:
            self._add_subtitles(files)

    def _add_subtitles(self, files: list[str]):
        if self.mode != "source" or not self.viewer.has_file:
            self.statusBar().showMessage("Open the video first, then drop its subtitles on it", 5000)
            self.viewer.overlay.osd("Open the video first, then add its subtitles", 2.5)
            return
        self.show_player()
        self.viewer.set_prop("sub-visibility", "yes")
        bad = [f for f in files if not self.viewer.add_subtitle(f)]
        self.viewer.overlay.osd(f"Can't read {os.path.basename(bad[0])}" if bad else "Subtitles added", 2)

    def _attach_subtitles(self):
        """After a video was opened: subtitles dropped with it, its captions from earlier, or new captions."""
        v, path = self.viewer, self.source_path
        subs, self._pending_subs = self._pending_subs, []
        if not sources.is_file(path):
            for f in subs:
                v.add_subtitle(f)
            return
        own = Path(path).stem.lower()
        for t in v.tracks("sub"):  # mpv also takes "Film 10.srt" for "Film 1"
            name = os.path.basename(t.get("external-filename") or "").lower()
            if name and (not name.startswith(own) or name[len(own):len(own) + 1].isalnum()):
                v.cmd("sub-remove", str(t["id"]))
        for f in subs:
            v.add_subtitle(f)
        tracks = v.tracks("sub")
        run = self.captions.running
        if run is not None and norm(run.path) == norm(path):
            if os.path.exists(run.live):
                v.add_subtitle(run.live, captions.TITLE)
            return
        have = captions.finished_captions(path)
        if have:
            mine = re.escape(Path(path).stem) + r"\.auto\.\w+\.srt$"  # a copy next to the video, loaded already
            if not any(re.search(mine, t.get("external-filename") or "", re.I) for t in tracks):
                v.add_subtitle(str(have[0]), captions.TITLE, have[1], select=not any(t.get("selected") for t in tracks))
        elif not tracks and bool(self.qs.value("captions/auto", False, type=bool)):
            QTimer.singleShot(1500, lambda: self._auto_captions(path))

    # ---------------------------------------------------------------- automatic captions
    def create_captions(self):
        if self.mode != "source" or not self.source_path or not self.viewer.has_file:
            self.viewer.overlay.osd("Open a video first")
            return
        if not sources.is_file(self.source_path):
            self.viewer.overlay.osd("Captions can be made for video files only", 2.5)
            return
        if not captions.available():
            QMessageBox.information(self, "Create captions", "The speech engine isn't installed with this copy of Lyrelight. "
                                    "Run setup.ps1, or install Lyrelight again.")
            return
        if not self.viewer.tracks("audio"):
            self.viewer.overlay.osd("This video has no sound")
            return
        run = self.captions.running
        if run is not None and not run.auto and QMessageBox.question(
                self, "Create captions", f"Captions for “{Path(run.path).name}” are still being made "
                f"({self._caption_progress:.0%}). Stop them and start this video?") != QMessageBox.Yes:
            return
        dlg = CaptionsDialog(self.qs, self.source_path, self)
        if dlg.exec() == QDialog.Accepted:
            self._start_captions(dlg.lang.currentData(), auto=False)

    def _start_captions(self, language: str, auto: bool):
        v = self.viewer
        if self._loaded != self.source_path or v.duration <= 0:
            return
        key = self.qs.value("captions/model", captions.default_model())
        if key not in captions.MODELS or not captions.has_model(key):
            return
        track = next((t for t in v.tracks("audio") if t.get("selected") and not t.get("external")), None)
        stream = track.get("ff-index") if track else None
        self.captions.start(captions.Request(
            path=self.source_path, duration=v.duration, start=0.0 if v.eof else v.time_pos, stream=stream,
            language=language, model=key, auto=auto, beside=bool(self.qs.value("captions/beside", False, type=bool)),
            translate=captions.MODELS[key].translates and bool(self.qs.value("captions/translate", False, type=bool))))

    def _auto_captions(self, path: str):
        run = self.captions.running
        if (path == self.source_path and self._loaded == path and self.mode == "source" and sources.is_file(path) and captions.available()
                and (run is None or run.auto) and not self._audio_only() and self.viewer.duration >= 10
                and self.viewer.tracks("audio") and not self.viewer.tracks("sub")):
            self._start_captions("auto", auto=True)

    def _toggle_auto_captions(self):
        on = self.act_auto_caps.isChecked()
        if on and not captions.available():
            self.create_captions()
            on = False
        elif on and not captions.has_model(self.qs.value("captions/model", captions.default_model())):
            on = CaptionsDialog(self.qs, "", self).exec() == QDialog.Accepted
        self.qs.setValue("captions/auto", on)
        self.act_auto_caps.setChecked(on)
        if on and self.mode == "source" and self.source_path and not self.viewer.tracks("sub"):
            self._auto_captions(self.source_path)

    def _is_current(self, req) -> bool:
        return self.mode == "source" and bool(self.source_path) and norm(req.path) == norm(self.source_path)

    def _on_captions_started(self, req):
        power.keep_awake("captions", system=True)
        self._on_captions_progress(req, 0.0)
        self.btn_captions.setToolTip(f"Captions for {Path(req.path).name}. Click to stop.")
        self.btn_captions.show()
        if self._is_current(req):
            self.viewer.overlay.osd("Creating captions: they appear as they're ready", 3)

    def _on_captions_progress(self, req, frac: float):
        self._caption_progress = frac
        self.btn_captions.setText(f"Creating captions  {frac:.0%}")

    def _on_captions_updated(self, req, srt: str):
        if self._is_current(req) and self._loaded == self.source_path:
            first = self.viewer.subtitle_track(srt) is None
            if first:  # new ones take over from earlier ones
                self.viewer.set_prop("sub-visibility", "yes")
            self.viewer.add_subtitle(srt, captions.TITLE, select=first)

    def _on_captions_finished(self, req, srt: str, msg: str):
        power.keep_awake("captions")
        self.btn_captions.hide()
        if self._is_current(req):
            live = self.viewer.subtitle_track(req.live)
            if srt:
                self.viewer.add_subtitle(srt, captions.TITLE, captions.language_of(srt),
                                         select=live is None or bool(live.get("selected")))
            if live is not None:
                self.viewer.cmd("sub-remove", str(live["id"]))
        if msg:
            if self._is_current(req):
                self.viewer.overlay.osd(msg, 4)
            self.statusBar().showMessage(f"{Path(req.path).name}: {msg}", 10000)

    def save_captions(self):
        have = captions.finished_captions(self.source_path) if sources.is_file(self.source_path) else None
        if not have:
            return
        p = Path(self.source_path)
        out, _ = QFileDialog.getSaveFileName(self, "Save the captions", str(p.with_name(f"{p.stem}.{have[1] or 'und'}.srt")),
                                             "Subtitles (*.srt)")
        if out:
            try:
                Path(out).write_bytes(have[0].read_bytes())
                self.statusBar().showMessage(f"Saved {out}", 8000)
            except OSError as e:
                QMessageBox.warning(self, "Save the captions", str(e))

    def _remove_models(self):
        size = captions.models_size()
        if not size:
            QMessageBox.information(self, "Speech models", "No speech models are downloaded.")
            return
        if QMessageBox.question(self, "Speech models", f"Remove the downloaded speech models and free {mb(size)}? Captions "
                                "already made stay. The next captions need the download again.") == QMessageBox.Yes:
            self.captions.stop()
            freed = captions.remove_models()
            self.qs.setValue("captions/auto", False)
            self.statusBar().showMessage(f"Freed {mb(freed)}", 5000)

    # ================================================================ media manager callbacks
    def _on_probed(self, path: str, info: MediaInfo):
        self.pool.update_info(path, info)
        if self.tl.clips and info.fps and self.tl.clips[0].path == path:
            self.tlv.fps = info.fps
        self.tlpanel.refresh()

    def _on_thumb(self, path: str, thumb: str):
        self.pool.set_thumb(path, thumb)
        pm = QPixmap(thumb)
        if not pm.isNull():
            self.tlv.thumbs[path] = pm
            self.tlpanel.refresh()

    # ================================================================ editor: building the timeline
    def _info(self, path: str) -> MediaInfo:
        return self.media.probe_sync(path)

    def _source_range(self) -> tuple[str, float, float] | None:
        path = self.source_path
        if not path:
            return None
        if not sources.is_file(path):
            QMessageBox.information(self, "Cannot add", "Only video files can be edited, not web links or discs.")
            return None
        info = self._info(path)
        if not info.ok:
            QMessageBox.warning(self, "Cannot add", f"{Path(path).name}: {info.error or 'unsupported'}")
            return None
        a, b = self.marks.get(path, [None, None])
        a = a or 0.0
        dur = info.duration or self.viewer.duration
        b = b if b is not None else dur
        if b - a <= 1e-3:
            return None
        return path, a, b

    def append_source(self):
        r = self._source_range()
        if r is None:
            return
        self.tl.clips.append(Clip(*r))
        self._commit("Append clip")
        self.tlv.zoom_fit() if len(self.tl.clips) == 1 else None
        self.viewer.overlay.osd("Appended to timeline", 0.9)
        if not self.act_editor.isChecked():
            self.act_editor.setChecked(True)
            self.toggle_editor()

    def insert_source(self):
        r = self._source_range()
        if r is None:
            return
        self.tl.insert_at_time(self.tlv.playhead, Clip(*r))
        self._commit("Insert clip")
        self.viewer.overlay.osd("Inserted at playhead", 0.9)

    def append_whole(self, files: list[str]):
        added = 0
        for f in files:
            info = self._info(f)
            if info.ok and info.duration > 0:
                self.tl.clips.append(Clip(f, 0.0, info.duration))
                added += 1
        if added:
            self._commit("Append clips")
            if len(self.tl.clips) == added:
                self.tlv.zoom_fit()

    def _on_timeline_drop(self, files: list[str], t: float):
        files = self._expand(files)
        self.import_media(files)
        pts = self.tl.edit_points()
        idx = min(range(len(pts)), key=lambda k: abs(pts[k] - t)) if self.tl.clips else 0
        added = 0
        for f in files:
            info = self._info(f)
            if info.ok and info.duration > 0:
                a, b = (self.marks.get(f, [None, None]) if f == self.source_path else (None, None))
                self.tl.insert(idx, Clip(f, a or 0.0, b if b is not None else info.duration))
                idx += 1
                added += 1
        if added:
            first = len(self.tl.clips) == added
            self._commit("Add clips")
            if first:
                self.tlv.zoom_fit()

    def split(self):
        uid = self.tl.split_at(self.tlv.playhead)
        if uid is None:
            self.viewer.overlay.osd("Nothing to split here", 0.8)
            return
        self._commit("Split clip")

    def delete_clip(self):
        uid = self.tlv.selected
        if uid is None:
            return
        i = self.tl.remove(uid)
        self.tlv.select(self.tl.clips[min(i, len(self.tl.clips) - 1)].uid if self.tl.clips else None)
        self._commit("Delete clip")

    def duplicate_clip(self):
        if self.tlv.selected is None:
            return
        uid = self.tl.duplicate(self.tlv.selected)
        if uid:
            self.tlv.select(uid)
            self._commit("Duplicate clip")

    def undo(self):
        label = self.history.undo()
        if label:
            self._after_history(f"Undo {label}")

    def redo(self):
        label = self.history.redo()
        if label:
            self._after_history(f"Redo {label}")

    def _after_history(self, msg):
        if self.tl.by_uid(self.tlv.selected) is None:
            self.tlv.select(None)
        self._set_dirty(True)
        self._refresh_editor()
        self.viewer.overlay.osd(msg, 0.9)
        if self.mode == "timeline":
            self._reload_timer.start()

    def _commit(self, label: str, reload: bool = True):
        was_empty = not self.history._current
        self.history.commit(label)
        if was_empty and self.tl.clips:
            QTimer.singleShot(50, self.tlv.zoom_fit)
        self._set_dirty(True)
        if self.tl.clips:
            info = self.media.get(self.tl.clips[0].path)
            if info and info.fps:
                self.tlv.fps = info.fps
        self._refresh_editor()
        if self.mode == "timeline":
            if reload:
                self._reload_timer.start()
            else:
                self._apply_segment(self.cur_seg)

    def _refresh_editor(self):
        self.tlpanel.refresh()
        clip = self.tl.by_uid(self.tlv.selected)
        self.inspector.show_clip(clip, self._clip_fps(clip))
        n = len(self.tl.clips)
        self.tlpanel.lbl_info.setText(f"{n} clip{'s' if n != 1 else ''}  ·  "
                                      f"{fmt_timecode(self.tl.duration, self.tlv.fps)}" if n else "")
        if self.mode == "timeline":
            self.transport.seek.ticks = self.tl.edit_points()[1:-1]
        self._update_title_badge()

    def _clip_fps(self, clip: Clip | None) -> float:
        if clip is None:
            return self.tlv.fps
        info = self.media.get(clip.path)
        return info.fps if info and info.fps else self.tlv.fps

    def _on_live_edit(self):
        clip = self.tl.by_uid(self.tlv.selected)
        self.inspector.show_clip(clip, self._clip_fps(clip))

    def _on_selection(self, uid):
        clip = self.tl.by_uid(uid)
        self.inspector.show_clip(clip, self._clip_fps(clip))

    def _on_inspector(self, uid: int, key: str, value: float):
        clip = self.tl.by_uid(uid)
        if clip is None:
            return
        setattr(clip, key, value)
        self.tlpanel.refresh()
        if key == "speed":
            self.inspector.show_clip(clip, self._clip_fps(clip))
        if self.mode == "timeline" and self.tl.index_of(uid) == self.cur_seg:
            self._apply_segment(self.cur_seg)
        self._set_dirty(True)
        self._commit_timer.start()

    def _reset_clip(self, uid: int):
        clip = self.tl.by_uid(uid)
        if clip is None:
            return
        for k in ("brightness", "contrast", "saturation", "gamma", "hue", "fade_in", "fade_out"):
            setattr(clip, k, 0.0)
        clip.speed = 1.0
        clip.volume = 1.0
        self._commit("Reset clip", reload=False)

    def _on_clip_action(self, name: str, uid):
        clip = self.tl.by_uid(uid)
        if clip is None:
            return
        if name == "split":
            self.split()
        elif name == "delete":
            self.tlv.select(uid)
            self.delete_clip()
        elif name == "duplicate":
            self.tlv.select(uid)
            self.duplicate_clip()
        elif name.startswith("speed_"):
            clip.speed = int(name.split("_")[1]) / 100.0
            self._commit("Change speed", reload=False)
        elif name == "reset":
            self._reset_clip(uid)
        elif name == "open_source":
            self.marks[clip.path] = [clip.src_in, clip.src_out]
            # match frame: open the source at the frame under the playhead if it's inside this clip
            i, local = self.tl.clip_at(self.tlv.playhead)
            start = clip.src_in + local * clip.speed if i == self.tl.index_of(uid) else clip.src_in
            self.open_file(clip.path, start=start)
            self.viewer.set_paused(True)

    def _on_tl_action(self, name: str):
        {"undo": self.undo, "redo": self.redo, "split": self.split, "delete": self.delete_clip,
         "append": self.append_source, "insert": self.insert_source, "export": self.export_timeline,
         "toggle_view": self.toggle_view_mode}[name]()

    def _on_timeline_seek(self, t: float):
        if self.mode != "timeline" and self.tl.clips:
            self._enter_timeline_mode(t)
            return
        self._seek_display(t)

    # ================================================================ source / timeline viewer modes
    def toggle_view_mode(self):
        if self.mode == "timeline":
            self._enter_source_mode()
        else:
            self._enter_timeline_mode(self.tlv.playhead)

    def _enter_timeline_mode(self, t: float | None = None):
        if not self.tl.clips:
            self.viewer.overlay.osd("The timeline is empty", 1.0)
            self.tlpanel.btn_view.setChecked(False)
            return
        if self.mode == "source" and self.source_path:
            self.source_resume = (self.source_path, self.viewer.time_pos)
        self._save_position()
        self._loaded = ""
        self.upnext.cancel()
        self._end_smart_subs()
        self.skipper.set([])
        self._reset_shuttle()
        self.mode = "timeline"
        self._apply_enh()
        if t is not None:
            self.tlv.playhead = t
        self._reload_timeline(pause=True)
        self._sync_marks()
        self._update_title_badge()
        self.setWindowTitle(f"Timeline — {paths.APP_NAME}")

    def _enter_source_mode(self):
        self.mode = "source"
        self.cur_seg = -1
        self._apply_enh()
        if self.source_resume and sources.exists(self.source_resume[0]):
            path, pos = self.source_resume
            self.source_path = path
            self.viewer.load(path, start=pos, pause=True)
            self.setWindowTitle(f"{sources.full_name(path)} — {paths.APP_NAME}")
        elif self.source_path:
            self.viewer.load(self.source_path, pause=True)
        else:
            self.viewer.stop()
        self._apply_segment(-1)
        self._sync_marks()
        self._update_title_badge()

    def _reload_timeline(self, pause: bool | None = None):
        if self.mode != "timeline":
            return
        if not self.tl.clips:
            self.viewer.stop()
            self.transport.seek.set_state(0, 0)
            self._update_time_label(0, 0)
            return
        self.tl.write_edl(self._edl_path)
        t = min(self.tlv.playhead, max(0.0, self.tl.duration - 1e-3))
        edl_t = self.tl.timeline_to_edl(t)
        if pause is None:
            pause = self.viewer.paused
        self.cur_seg = -1
        self.viewer.load(str(self._edl_path), start=edl_t, pause=pause, keep_view=True)
        self.transport.seek.ticks = self.tl.edit_points()[1:-1]

    # ================================================================ projects
    def new_project(self):
        if not self._maybe_save():
            return
        self.tl.clips = []
        self.history.reset()
        self.project_path = None
        self._set_dirty(False)
        self.tlv.select(None)
        if self.mode == "timeline":
            self._enter_source_mode()
        self._refresh_editor()

    def open_project_dialog(self):
        if not self._maybe_save():
            return
        start = self.qs.value("project_dir", str(Path.home() / "Videos"))
        path, _ = QFileDialog.getOpenFileName(self, "Open project", start, "Lyrelight project (*.egproj)")
        if path:
            self.open_project(path)

    def open_project(self, path: str):
        try:
            clips, media, settings = load_project(path)
        except Exception as e:
            QMessageBox.warning(self, "Open project", f"Could not open project:\n{e}")
            return
        self.show_player(resume=False)
        if self.isFullScreen() and not self.movie.active:
            self._leave_full()
        self.qs.setValue("project_dir", os.path.dirname(path))
        self.import_media([m for m in media if os.path.exists(m)])
        self.import_media([c.path for c in clips if os.path.exists(c.path)])
        for c in clips:
            self.media.probe_sync(c.path) if os.path.exists(c.path) else None
        self.tl.clips = clips
        self.history.reset()
        self.project_path = path
        self._set_dirty(False)
        if not self.act_editor.isChecked():
            self.act_editor.setChecked(True)
            self.toggle_editor()
        self._refresh_editor()
        self.tlv.zoom_fit()
        missing = [c.path for c in clips if not os.path.exists(c.path)]
        if missing:
            QMessageBox.warning(self, "Open project", "Some media files are missing:\n" + "\n".join(missing[:8]))
        self.statusBar().showMessage(f"Opened project {path}", 5000)

    def save_project(self, ask: bool = False) -> bool:
        path = self.project_path
        if ask or not path:
            start = self.project_path or os.path.join(self.qs.value("project_dir", str(Path.home() / "Videos")),
                                                      "Untitled.egproj")
            path, _ = QFileDialog.getSaveFileName(self, "Save project", start, "Lyrelight project (*.egproj)")
            if not path:
                return False
        try:
            save_project(path, self.tl, self.pool.paths(), {"fps": self.tlv.fps})
        except OSError as e:
            QMessageBox.warning(self, "Save project", str(e))
            return False
        self.project_path = path
        self.qs.setValue("project_dir", os.path.dirname(path))
        self._set_dirty(False)
        self.statusBar().showMessage(f"Saved {path}", 5000)
        return True

    def _set_dirty(self, d: bool):
        self.dirty = d

    def _maybe_save(self) -> bool:
        if not self.dirty or not self.tl.clips:
            return True
        r = QMessageBox.question(self, paths.APP_NAME, "Save changes to the timeline project?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Cancel:
            return False
        if r == QMessageBox.Save:
            return self.save_project()
        return True

    # ================================================================ export
    def export_timeline(self):
        if not self.tl.clips:
            QMessageBox.information(self, "Export", "The timeline is empty. Add clips first (Ctrl+E opens the "
                                                    "editor; F12 appends the viewer's In→Out range).")
            return
        for c in self.tl.clips:
            self.media.probe_sync(c.path)
        base = Path(self.project_path).stem if self.project_path else "Timeline"
        d = self.qs.value("export/dir", str(Path.home() / "Videos"))
        self._run_export(copy.deepcopy(self.tl.clips), os.path.join(d, f"{base}.mkv"), "Timeline")

    def export_source(self):
        r = self._source_range()
        if r is None:
            QMessageBox.information(self, "Export", "Open a video first, then mark In (I) and Out (O).")
            return
        path, a, b = r
        d = self.qs.value("export/dir", os.path.dirname(path))
        self._run_export([Clip(path, a, b)], os.path.join(d, f"{Path(path).stem}_cut.mkv"),
                         f"{Path(path).name}  {fmt_timecode(a, self.fps())} → {fmt_timecode(b, self.fps())}")

    def _run_export(self, clips, default_out, title):
        was_paused = self.viewer.paused
        self.viewer.set_paused(True)
        dlg = ExportDialog(clips, self.media, default_out, self.qs, title, self)
        power.keep_awake("export", system=True)
        dlg.exec()
        power.keep_awake("export")
        if not was_paused:
            self.viewer.set_paused(False)

    # ================================================================ updates
    def _set_update_badge(self, info):
        b = self.btn_update
        if info is not None and info.is_newer:
            b.setText(f"  ↑  Update to {info.version}  ")
            b.setToolTip(f"Lyrelight {info.version} is available (you have {paths.APP_VERSION}). Click to download and install "
                         f"it now, from GitHub: Lyrelight closes and opens again as {info.version}.")
            theme.styled(b, lambda: f"QToolButton {{ background: {theme.ACCENT}; color: {theme.ON_ACCENT}; font-weight: 600; "
                                    f"border-radius: 4px; padding: 1px 6px; }}")
        else:
            b.setText(f"v{paths.APP_VERSION}  ·  Check for updates")
            b.setToolTip("Check for a newer version of Lyrelight")
            theme.styled(b, lambda: f"QToolButton {{ color: {theme.TEXT_DIM}; padding: 1px 6px; }}"
                                    f"QToolButton:hover {{ color: {theme.TEXT}; }}")

    def _on_update_badge(self):
        """The button at the bottom right: with a newer version found, one click updates; otherwise it looks"""
        info = self._update_info
        self.check_updates(info if info is not None and info.is_newer else None)

    def check_updates(self, install: updater.UpdateInfo | None = None):
        """The update window: it looks for a newer version, or with `install` (one found) downloads and installs it at once"""
        if not isinstance(install, updater.UpdateInfo):     # a menu's or a button's "checked", passed along by Qt
            install = None
        if self._update_dialog is not None:
            self._update_dialog.raise_()
            if install is not None:
                self._update_dialog.install_now(install)
            return
        dlg = UpdateDialog(self.qs, self._prepare_update, self._set_updating, self._finish_update, self, install=install)
        dlg.available.connect(self._on_update_found)
        self._update_dialog = dlg
        dlg.finished.connect(lambda _=0: setattr(self, "_update_dialog", None))
        dlg.show()

    def _auto_update_check(self):
        # one quiet background check per start (a folder read or a single GitHub API call)
        if bool(self.qs.value("update/auto", True, type=bool)):
            self._auto_checker.start(update_source(self.qs))

    def _on_auto_check(self, info, err):
        if err or info is None:
            return  # stay quiet on startup; the dialog shows errors when asked
        self.qs.setValue("update/last", time.time())
        self._on_update_found(info if info.is_newer else None)
        if info.is_newer:
            self.statusBar().showMessage(f"Lyrelight {info.version} is available — click “Update” "
                                         f"at the bottom right to install it.", 15000)

    def _on_update_found(self, info):
        self._update_info = info
        self._set_update_badge(info)

    def _prepare_update(self) -> bool:
        if not self._maybe_save():
            return False
        self.dirty = False
        return True

    def _set_updating(self, on: bool):
        self._updating = on  # setup's Restart Manager may now close us without any save prompt
        if on:
            self.viewer.set_paused(True)

    def _finish_update(self):
        self._updating = True
        self.close()

    # ================================================================ misc
    def register_assoc(self):
        try:
            n = fileassoc.register()
        except OSError as e:
            QMessageBox.warning(self, paths.APP_NAME, f"Could not register: {e}")
            return
        QMessageBox.information(self, paths.APP_NAME,
                                f"Lyrelight now appears under “Open with” for {n} media file types.\n\n"
                                "To make it the default player: right-click a video → Open with → "
                                "Choose another app → Lyrelight → Always.")

    def show_default_dialog(self, *_, auto: bool = False):
        """Guide for making Lyrelight the default video player (Tools menu, or the installer checkbox)."""
        if self._default_dialog is not None:
            self._default_dialog.raise_()
            return
        dlg = DefaultPlayerDialog(self, auto=auto)
        self._default_dialog = dlg
        dlg.finished.connect(lambda _=0: setattr(self, "_default_dialog", None))
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.show()

    def unregister_assoc(self):
        fileassoc.unregister()
        QMessageBox.information(self, paths.APP_NAME, "Explorer integration removed.")

    def _clear_cache(self):
        n = 0
        for f in paths.cache_dir().glob("*"):
            try:
                f.unlink()
                n += 1
            except OSError:
                pass
        self.statusBar().showMessage(f"Removed {n} cached files", 4000)

    def show_shortcuts(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Keyboard & mouse")
        lay = QVBoxLayout(dlg)
        t = QPlainTextEdit(SHORTCUTS)
        t.setReadOnly(True)
        t.setStyleSheet("font-family: Consolas; font-size: 12px;")
        t.setMinimumSize(QSize(640, 620))
        lay.addWidget(t)
        dlg.exec()

    def show_about(self):
        mpv_ver = self.viewer.prop("mpv-version", "mpv")
        ff_ver = self.viewer.prop("ffmpeg-version", "?")
        QMessageBox.about(self, f"About {paths.APP_NAME}",
                          f"<h3>{paths.APP_NAME} {paths.APP_VERSION}</h3>"
                          "<p>Fast, lightweight video player with frame-accurate scrubbing, "
                          "any-percentage speed control, pixel-level inspection and a mini editor.</p>"
                          f"<p>Playback: {mpv_ver} (libmpv) · FFmpeg {ff_ver}<br>"
                          "UI: Qt for Python (PySide6)</p>"
                          "<p>libmpv and FFmpeg are licensed under the GPL / LGPL. Captions: whisper.cpp with "
                          "OpenAI's Whisper models and Silero VAD (MIT).</p>")

    def showEvent(self, e):
        super().showEvent(e)
        if hasattr(self, "tray"):
            self.tray.window_shown()
        if self.pages.currentIndex() == 0:
            self.browser.take_keyboard()
        QTimer.singleShot(0, self, self._apply_on_top)

    def closeEvent(self, e):
        if self.tray.keeps(e):   # × or Alt+F4, with the window kept in the notification area: everything goes on playing
            e.ignore()
            self.tray.hide_window()
            return
        run = self.captions.running
        if run is not None and not run.auto and not self._updating and QMessageBox.question(
                self, paths.APP_NAME, f"Captions for “{Path(run.path).name}” are still being made "
                f"({self._caption_progress:.0%}). Close anyway?") != QMessageBox.Yes:
            e.ignore()
            return
        if not self._updating and not self._maybe_save():
            e.ignore()
            return
        self._closing = True
        self.saver.end(True)
        if self._settings_dialog is not None:
            self._settings_dialog.close()
        if self._music is not None:
            self._music.shutdown()
        self.alarms.shutdown()
        self.lists.save()
        self._step_timer.stop()
        self._place_timer.stop()
        self.saver.shutdown()
        self.media_keys.blockSignals(True)  # nothing more from outside
        if self.movie.active:
            self.leave_movie()
        self._saver_unfill()
        if self._music_full is not None:
            maxed, self._music_full = self._music_full, None
            self._exit_full(maxed)
        elif self.isFullScreen():
            self._leave_full()
        self.qs.setValue("geometry", self.saveGeometry())
        self.qs.setValue("split_main", self.main_split.saveState())
        self.qs.setValue("split_top", self.top_split.saveState())
        self.qs.setValue("editor", self.act_editor.isChecked())
        self._save_position()
        self.positions.save()
        self.upnext.cancel()
        self.movie.shutdown()
        self.qpanel.shutdown()
        self.dimmer.close()
        self.speaker.shutdown()
        self._queue_timer.stop()
        self._save_queue()
        self.captions.shutdown()
        power.keep_awake("playback")
        self.browser.shutdown()
        self.media.shutdown()
        self._media_timer.stop()
        self._media_tick.stop()
        self._taskbar_tick.stop()
        self.media_keys.stop()
        self.taskbar.shutdown()
        self.viewer.shutdown()
        self.tray.shutdown()
        super().closeEvent(e)
        QTimer.singleShot(0, QApplication.quit)   # windows of its own may still be open, or this one was hidden
