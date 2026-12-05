"""All of Lyrelight's settings in one window. The menus and panels change the same settings; this window follows them."""
from __future__ import annotations

import os

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (QAbstractButton, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from . import access, motion, paths, saver, taskbar, theme, titlebar, tray, updater
from .access_dialog import PAGES as ACCESS_PAGES
from .access_dialog import AccessPages
from .enhance_panel import EnhancePanel
from .form import Form

PAGES = ("General", "Videos", "Picture", "Sound", "Subtitles and captions", "Music", "Media browser", "Screen saver")
HEADER = "Accessibility"


class Values:
    """Settings that are kept in different places, for a Form: each key has a way to read it and a way to change it."""

    def __init__(self, items: dict):
        self.items = items

    def __getitem__(self, key):
        return self.items[key][0]()

    def set(self, key, value):
        if self[key] != value:
            self.items[key][1](value)


class Folders(QWidget):
    """The whole PC or these folders. Every change counts at once."""

    def __init__(self, what: str, whole: str, note: str, other: str, read, write):
        super().__init__()
        self.read, self.write, self.what = read, write, what
        self.whole, self.other = QCheckBox(whole), QCheckBox(other)
        hint = QLabel(note)
        hint.setProperty("dim", True)
        hint.setWordWrap(True)
        hint.setContentsMargins(22, 0, 0, 0)
        self.other.setStyleSheet("margin-left: 22px;")
        self.list = QListWidget()
        self.list.setAccessibleName(f"Folders of {what}")
        self.list.setMinimumHeight(110)
        self.list.setMaximumHeight(170)
        add, self.rem = QPushButton("Add a folder…"), QPushButton("Remove")
        for b in (add, self.rem):
            b.setAutoDefault(False)
        side = QVBoxLayout()
        side.addWidget(add)
        side.addWidget(self.rem)
        side.addStretch(1)
        row = QHBoxLayout()
        row.addWidget(self.list, 1)
        row.addLayout(side)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self.whole)
        lay.addWidget(hint)
        lay.addWidget(self.other)
        lay.addWidget(QLabel("Folders, with everything inside them:"))
        lay.addLayout(row)
        add.clicked.connect(self._add)
        self.rem.clicked.connect(self._remove)
        self.whole.toggled.connect(lambda _on: self._save())
        self.other.toggled.connect(lambda _on: self._save())
        self.list.currentRowChanged.connect(lambda r: self.rem.setEnabled(r >= 0))
        self._now: tuple = ()

    def refresh(self):
        now = self.read()
        if now == self._now:
            return
        self._now = now
        folders, whole, other = now
        for c, on in ((self.whole, whole), (self.other, other)):
            c.blockSignals(True)
            c.setChecked(on)
            c.blockSignals(False)
        self.other.setEnabled(whole)
        self.list.clear()
        self.list.addItems(folders)
        self.rem.setEnabled(self.list.currentRow() >= 0)

    def _folders(self) -> list[str]:
        return [self.list.item(i).text() for i in range(self.list.count())]

    def _add(self):
        d = QFileDialog.getExistingDirectory(self, f"A folder with {self.what}", os.path.expanduser("~"))
        if d and os.path.normcase(os.path.normpath(d)) not in [os.path.normcase(f) for f in self._folders()]:
            self.list.addItem(os.path.normpath(d))
            self._save()

    def _remove(self):
        r = self.list.currentRow()
        if r >= 0:
            self.list.takeItem(r)
            self._save()

    def _save(self):
        self.other.setEnabled(self.whole.isChecked())
        now = (self._folders(), self.whole.isChecked(), self.other.isChecked())
        if now != self._now:
            self._now = now
            self.write(*now)


class SettingsDialog(QDialog, AccessPages, Form):
    restartRequested = Signal()
    testVoice = Signal()
    equalizerRequested = Signal()
    _label_width = 110

    def __init__(self, window):
        super().__init__(window)
        self.w = window
        self.a, self.e = window.access, window.enh
        self._scale = window.scale
        self._start_form(self.a)
        self._groups: list[list[QWidget]] = []
        self._words: dict[int, str] = {}
        self._folders: list[Folders] = []
        self.setWindowTitle("Settings")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        area = (window.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        self.resize(min(920, area.width() - 40), min(680, area.height() - 60))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 10)
        body = QHBoxLayout()
        body.setSpacing(0)
        side = QWidget()
        side.setObjectName("settingsSide")
        side.setAttribute(Qt.WA_StyledBackground)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(10, 12, 0, 0)
        sl.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a setting")
        self.search.setAccessibleName("Find a setting")
        self.search.setClearButtonEnabled(True)
        for b in self.search.findChildren(QAbstractButton):
            b.setAccessibleName("Empty the search")
        self.search.setStyleSheet("margin-right: 10px;")
        self.list = QListWidget()
        self.list.setObjectName("accessPages")
        self.list.setAccessibleName("Pages")
        self.list.setFixedWidth(210)
        self.list.setFrameShape(QFrame.NoFrame)
        sl.addWidget(self.search)
        sl.addWidget(self.list, 1)
        side.setFixedWidth(220)
        self.pages = motion.pages(QStackedWidget(), 10)
        self._items: list[QListWidgetItem] = []
        builders = (self._general, self._videos, self._picture_page, self._sound_page, self._subtitles_page, self._music, self._browser,
                    self._saver) + (self._seeing, self._captions, self._hearing, self._spoken, self._keyboard)
        for i, (name, build) in enumerate(zip(PAGES + ACCESS_PAGES, builders)):
            if i == len(PAGES):
                head = QListWidgetItem(HEADER.upper())
                head.setFlags(Qt.NoItemFlags)
                f = QFont(self.list.font())
                f.setPointSizeF(f.pointSizeF() * .85)
                head.setFont(f)
                self.list.addItem(head)
                self._header = head
            item = QListWidgetItem(("   " if i >= len(PAGES) else "") + name)
            item.setData(Qt.UserRole, i)
            self.list.addItem(item)
            self._items.append(item)
            self._settings = self.a if i >= len(PAGES) else self.e
            self.pages.addWidget(self._make_page(name, build))
        self._settings = self.a
        self.list.currentItemChanged.connect(lambda item, _old: item is not None and self.pages.setCurrentIndex(item.data(Qt.UserRole)))
        self.list.setCurrentItem(self._items[0])
        self.nothing = QLabel("Nothing found.")
        self.nothing.setProperty("dim", True)
        self.nothing.setAlignment(Qt.AlignCenter)
        self.nothing.hide()
        right = QVBoxLayout()
        right.addWidget(self.pages, 1)
        right.addWidget(self.nothing, 1)
        body.addWidget(side)
        body.addLayout(right, 1)
        lay.addLayout(body, 1)
        row = QHBoxLayout()
        row.setContentsMargins(14, 6, 12, 0)
        ver = QLabel(f"{paths.APP_NAME} {paths.APP_VERSION}")
        ver.setProperty("dim", True)
        self.lbl_restart = QLabel("The new size shows after a restart.")
        self.lbl_restart.setProperty("dim", True)
        self.btn_restart = QPushButton("Restart now")
        self.btn_restart.setAutoDefault(False)
        self.btn_close = QPushButton("Close")
        self.btn_close.setDefault(True)
        row.addWidget(ver)
        row.addStretch(1)
        row.addWidget(self.lbl_restart)
        row.addWidget(self.btn_restart)
        row.addWidget(self.btn_close)
        lay.addLayout(row)
        self.btn_close.clicked.connect(self.close)
        self.btn_restart.clicked.connect(self.restartRequested)
        self.search.textChanged.connect(self._find)
        self.equalizerRequested.connect(window.show_equalizer)
        self._soon = QTimer(self, singleShot=True, interval=0, timeout=self.refresh)
        self.e.changed.connect(lambda _k: self._soon.start())
        self.a.changed.connect(lambda _k: self._soon.start())
        self._heard = None
        access.make_keyboard(self)
        self.refresh()

    def sizeHint(self):
        return QSize(920, 680)

    # ---------------------------------------------------------------- the window
    def show_page(self, name: str):
        names = PAGES + ACCESS_PAGES
        if name in names:
            if self.search.text():
                self.search.clear()
            self.list.setCurrentItem(self._items[names.index(name)])

    @property
    def page(self) -> str:
        return (PAGES + ACCESS_PAGES)[self.pages.currentIndex()]

    def event(self, e):
        if e.type() == QEvent.WindowActivate:   # something may have been changed in a menu meanwhile
            self.refresh()
        return super().event(e)

    def refresh(self):
        self._listen()
        self.refresh_form()
        self._refresh_access()
        for f in self._folders:
            f.refresh()
        self._fill_devices()
        waiting = abs(access.wanted_scale(self.a.qs) - self._scale) > 0.01
        self.lbl_restart.setVisible(waiting)
        self.btn_restart.setVisible(waiting)

    def _listen(self):
        """The music player exists only once the Music tab has been opened."""
        p = self.w._music
        if p is not None and self._heard is not p:
            self._heard = p
            p.player.settingsChanged.connect(lambda _k: self._soon.start())
            p.lookChanged.connect(lambda _i: self._soon.start())

    # ---------------------------------------------------------------- building
    def _make_page(self, name: str, build) -> QScrollArea:
        box = QWidget()
        self._outer = QVBoxLayout(box)
        self._outer.setContentsMargins(22, 14, 22, 16)
        self._outer.setSpacing(4)
        head = QLabel(name)
        f = QFont(head.font())
        f.setPixelSize(22)
        f.setWeight(QFont.DemiBold)
        head.setFont(f)
        head.setAccessibleName(name)
        self._outer.addWidget(head)
        self._box = self._outer
        self._groups.append([])
        build()
        self._outer.addStretch(1)
        area = QScrollArea()
        area.setObjectName("accessArea")
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setFocusPolicy(Qt.NoFocus)
        area.setWidget(box)
        return area

    def _title(self, text: str, note: str = ""):
        """Each title begins a group of its own, which a search can show or leave out."""
        g = QWidget()
        lay = QVBoxLayout(g)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)
        self._outer.addWidget(g)
        self._groups[-1].append(g)
        self._box = lay
        Form._title(self, text, note)

    def _button(self, *items, link: bool = False):
        row = QHBoxLayout()
        row.setSpacing(8)
        made = []
        for text, slot in items:
            b = QPushButton(text)
            b.setAutoDefault(False)
            if link:
                b.setObjectName("linkButton")
                b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(slot)
            row.addWidget(b)
            made.append(b)
        row.addStretch(1)
        self._box.addSpacing(4)
        self._box.addLayout(row)
        return made

    def _more(self, text: str, page: str):
        """A link to another page (the enhancement panel's subtitle part uses it)."""
        self._button((text, lambda: self.show_page(page)), link=True)

    def _use(self, values):
        self._settings = values
        return values

    # ---------------------------------------------------------------- finding
    def _text(self, g: QWidget) -> str:
        t = self._words.get(id(g))
        if t is None:
            parts = []
            for c in g.findChildren(QWidget):
                if isinstance(c, (QLabel, QAbstractButton)):
                    parts.append(c.text())
                elif isinstance(c, QComboBox):
                    parts += [c.itemText(i) for i in range(c.count())]
                parts.append(c.accessibleName())
            t = self._words[id(g)] = " ".join(parts).lower().replace("&", "")
        return t

    def _find(self, text: str):
        q = " ".join(text.lower().split())
        names = PAGES + ACCESS_PAGES
        shown = []
        for i, (name, groups) in enumerate(zip(names, self._groups)):
            whole = not q or q in name.lower()
            hit = whole
            for g in groups:
                on = whole or all(w in self._text(g) for w in q.split())
                g.setVisible(on)
                hit = hit or on
            self._items[i].setHidden(not hit)
            if hit:
                shown.append(i)
        self._header.setHidden(not any(i >= len(PAGES) for i in shown))
        self.nothing.setVisible(not shown)
        self.pages.setVisible(bool(shown))
        cur = self.pages.currentIndex()
        if shown and cur not in shown:
            self.list.setCurrentItem(self._items[shown[0]])

    # ---------------------------------------------------------------- pages
    def _general(self):
        w, qs = self.w, self.w.qs
        self._use(Values({
            "intro": (lambda: w.saver.intro_kind, w.saver.set_intro),
            "updates": (lambda: bool(qs.value("update/auto", True, type=bool)), lambda v: qs.setValue("update/auto", v)),
            "on_top": (lambda: str(qs.value("view/on_top", "off")), w._set_on_top),
            "login": (tray.starts_with_windows, w.tray.set_starts_with_windows),
            "login_how": (lambda: tray.start_how(qs), lambda v: qs.setValue("window/start_how", v)),
            "close_tray": (w.tray.close_to_tray, w.tray.set_close_to_tray),
            "title_bar": (lambda: bool(qs.value(titlebar.KEY, False, type=bool)), w.set_windows_title_bar),
            "theme": (lambda: theme.wanted(qs), w.set_theme),
        }))
        self._title("Theme", "Graphite is a softer grey, easier on some eyes than near-black; Midnight is true black, for OLED "
                    "screens. Same as Windows follows Windows' light or dark mode (Settings, Personalization, Colors) with "
                    "Light or Dark. High contrast is under Accessibility.")
        self._choice("theme", *theme.LOOKS)
        self._title("When Lyrelight starts", "Opened without a video, song or sound, it begins with its title.")
        self._choice("intro", ("short", "Short intro"), ("long", "Long, with the world behind it"), ("off", "No intro"))
        self._button(("Show the intro now", w._show_intro))
        self._title("With Windows", "Off unless you switch it on. Windows lists it with its startup apps, where it can be switched "
                    "off too.")
        login = self._check("login", "Start Lyrelight when you sign in to Windows")
        self._choice("login_how", ("tray", "In the notification area"), ("min", "Minimized"), ("window", "In its window"))
        how = self._box.itemAt(self._box.count() - 1).widget()
        login.toggled.connect(how.setEnabled)
        self._sync.append(lambda: how.setEnabled(login.isChecked()))
        self._title("Closing the window")
        keep = self._check("close_tray", "Keep Lyrelight running in the notification area",
                           "Closing the window with × or Alt+F4 then hides it there, and music and videos go on playing. Click the "
                           "icon by the clock to bring the window back; right-click it to play, pause, skip or quit. File → Exit "
                           "always quits.")
        keep.setEnabled(tray.Tray.available())
        self._title("Updates", "New versions come from Lyrelight's releases on GitHub. When one is found, “Update to …” "
                               "shows at the bottom right: one click downloads it, checks that Lyrelight's release key signed "
                               "it, installs it, and Lyrelight opens again as the new version. An update that isn't signed is "
                               "never installed.")
        self._check("updates", "Look for a new version when Lyrelight starts", "Nothing is installed without asking you.")
        self._button(("Look for updates now…", w.check_updates))
        self._title("Above other windows", "Full screen isn't affected; the mini player is always on top.")
        self._choice("on_top", ("off", "Never"), ("playing", "While a video plays"), ("always", "Always"))
        self._title("Title bar", "Lyrelight's top row has its name and the minimize, maximize and close buttons, in place of "
                    "Windows' title bar. Drag the row to move the window; double-click it to maximize.")
        self._check("title_bar", "Use Windows' title bar", "Windows' own title bar comes back above the row.")
        self._use(self.a)
        self._title("Animations", "Pages fade in, panels slide in, menus drop into place and lists glide. “Like "
                    "Windows” follows Windows' animation effects (Settings, Accessibility, Visual effects). Off is the same as "
                    "Less motion under Accessibility.")
        self._choice("motion", ("auto", "Like Windows"), ("off", "On"), ("on", "Off"))
        self._combo("pace", "Speed", (("slow", "Slower"), ("usual", "Usual"), ("quick", "Quicker")))
        self._check("smooth", "Smooth scrolling", "The mouse wheel glides lists and pages instead of jumping. A touchpad glides anyway.")
        self._use(self.e)
        self._title("Windows")
        self._check("media_controls", "Windows media controls and media keys", "What plays shows in the volume menu and on the lock screen.")
        if updater.installed_dir() is not None:
            self._button(("Make Lyrelight the default player…", w.show_default_dialog))
        else:
            self._button(("Add “Open with Lyrelight” to Explorer", w.register_assoc), ("Remove it", w.unregister_assoc))
        self._use(Values({
            "tb_buttons": (lambda: taskbar.wants(qs, taskbar.KEY_BUTTONS), lambda v: w.set_taskbar(taskbar.KEY_BUTTONS, v)),
            "tb_progress": (lambda: taskbar.wants(qs, taskbar.KEY_PROGRESS), lambda v: w.set_taskbar(taskbar.KEY_PROGRESS, v)),
            "tb_jump": (lambda: taskbar.wants(qs, taskbar.KEY_JUMP), lambda v: w.set_taskbar(taskbar.KEY_JUMP, v)),
            "tb_count": (lambda: taskbar.count(qs), w.set_taskbar_count),
        }))
        self._title("Taskbar", "Point at Lyrelight's taskbar button for its preview; right-click the button for the list.")
        self._check("tb_buttons", "Previous, play and next under the preview")
        self._check("tb_progress", "How far the song or video is, on the taskbar button",
                    "Green while it plays, yellow while it's paused.")
        jump = self._check("tb_jump", "Recent videos and playlists when the taskbar button is right-clicked",
                           "A click plays it here. Windows shows the list only while “Show recently opened items in Start, Jump "
                           "Lists and File Explorer” is on (Windows Settings, Personalization, Start).")
        many = self._slider("tb_count", "How many of each", taskbar.COUNTS[0], taskbar.COUNTS[1])
        jump.toggled.connect(many.setEnabled)
        self._sync.append(lambda: many.setEnabled(jump.isChecked()))
        self._button(("Bring back what was taken off the list", w.taskbar.forget_removed))
        self._title("Your settings", "Settings, places, favourites and the queue in a file; from one, the parts you choose.")
        self._button(("Back up settings…", w.back_up), ("Restore settings…", w.restore))
        self._title("Keys", "Every shortcut, and what the mouse does where.")
        self._button(("Keyboard shortcuts (F1)", w.show_shortcuts))

    def _videos(self):
        w = self.w

        def action(a, apply):
            def put(v):
                a.setChecked(v)
                apply()
            return lambda: a.isChecked(), put
        self._use(Values({
            "autoplay": action(w.act_autoplay, w._toggle_autoplay),
            "resume": action(w.act_resume, w._toggle_resume),
            "movie": (lambda: w.act_movie_always.isChecked(), w._set_movie_always),
            "click": action(w.act_click, w._toggle_click),
            "frames": (lambda: w.show_frames, lambda v: w.toggle_time_format()),
        }))
        self._title("Playing")
        self._check("autoplay", "Play the next video by itself", "From the folder, the list or the queue.")
        self._check("resume", "Continue videos where they were stopped")
        self._button(("Forget where videos were stopped", w._forget_positions))
        self._check("movie", "Open videos in movie mode", "Full screen with nothing but the film.")
        self._check("click", "A click on the video plays or pauses it")
        self._check("frames", "Show frame numbers instead of seconds")
        self._use(self.e)
        self._title("Skip intros", "From the video's chapters, or by comparing the sound of neighbouring episodes.")
        self._choice("skip_intro", ("off", "Off"), ("button", "Button"), ("auto", "Automatic"))
        self._title("Skip credits")
        self._choice("skip_credits", ("off", "Off"), ("button", "Button"), ("auto", "Automatic"))
        self._title("Watching")
        self._check("smart_subs", "Subtitles when you need them", "Shown for a moment after skipping back, and while muted.")
        self._check("still", "Ask \"Are you still watching?\"", "After 3 videos and 90 minutes without touching anything.")
        self._check("remember_queue", "Remember the queue")
        self._check("everywhere", "Enhancements in the normal player too", "Otherwise sound and picture changes work in movie mode only.")
        self._title("Dim the other monitors", "In movie mode. They light up again while the pointer is on them.")
        self._slider("dim", "Dim", 0, 95, " %")

    def _picture_page(self):
        w = self.w
        self._use(Values({
            "full": (w._fullscreen_kind, w._set_fullscreen_kind),
            "quality": (lambda: w.viewer.quality, w._set_quality),
            "hwdec": (lambda: str(w.qs.value("hwdec", "auto-safe")), w._set_hwdec),
        }))
        self._title("Full screen", "Borderless never interrupts the monitor's signal. Exclusive lets the graphics driver take the screen "
                                   "over, which makes some monitors go black for a couple of seconds.")
        self._choice("full", ("borderless", "Borderless"), ("exclusive", "Exclusive"))
        self._title("How sharp it's drawn")
        self._choice("quality", ("high", "Best detail"), ("balanced", "Balanced"), ("fast", "Fast, for weak graphics"))
        self._title("Decoding", "Automatic lets the graphics card decode, which is quicker and quieter.")
        self._choice("hwdec", ("auto-safe", "Automatic"), ("auto-copy-safe", "Automatic, copied back"), ("no", "Processor only"))
        self._use(self.e)
        self._box = self._outer
        EnhancePanel._picture(self)

    def _sound_page(self):
        self._use(self.e)
        EnhancePanel._sound(self)
        self.device.setFocusPolicy(Qt.TabFocus)

    def _subtitles_page(self):
        w, qs = self.w, self.w.qs

        def auto(on):
            w.act_auto_caps.setChecked(on)
            w._toggle_auto_captions()
        self._use(Values({
            "auto": (lambda: w.act_auto_caps.isChecked(), auto),
            "translate": (lambda: bool(qs.value("captions/translate", False, type=bool)), lambda v: qs.setValue("captions/translate", v)),
            "beside": (lambda: bool(qs.value("captions/beside", False, type=bool)), lambda v: qs.setValue("captions/beside", v)),
        }))
        self._title("Automatic captions", "Lyrelight listens to the sound and writes captions, on this PC: nothing is uploaded.")
        self._check("auto", "Make captions by itself for videos without subtitles")
        self._check("translate", "Translate them to English")
        self._check("beside", "Also save an .srt file next to the video, for other players")
        self._button(("Language and quality…", self._caption_quality))
        self._use(self.e)
        EnhancePanel._subtitles(self)
        self._more("Showing captions, and captions for deaf and hard of hearing viewers…", "Hearing")

    def _caption_quality(self):
        from .captions_dialog import CaptionsDialog
        CaptionsDialog(self.w.qs, "", self).exec()

    def _music(self):
        w, qs = self.w, self.w.qs

        def player():
            return w._music.player if w._music is not None else None

        def kept(key, default, kind):
            def get():
                p = player()
                return getattr(p, key) if p is not None else kind(qs.value("music/" + key, default, type=kind))

            def put(v):
                p = player()
                if p is not None:
                    p.set(key, v)
                else:
                    qs.setValue("music/" + key, v)
            return get, put

        def rule(key, default, kind):
            """what the library keeps and puts together: the music player uses it once it stops changing"""
            def put(v):
                if w._music is not None:
                    w._music.set_rule(key, v)
                else:
                    qs.setValue("music/" + key, v)
            return lambda: kind(qs.value("music/" + key, default, type=kind)), put

        def copies(key):
            """what makes two songs one: the lists show it at once"""
            def put(v):
                if w._music is not None:
                    w._music.set_copies(key, bool(v))
                else:
                    qs.setValue("music/" + key, bool(v))
            return lambda: qs.value("music/" + key, True, type=bool), put

        def disc(key, default, kind):
            """working the library out: the music player uses it at once"""
            def put(v):
                if w._music is not None:
                    w._music.set_discover(key, kind(v))
                else:
                    qs.setValue("music/discover_" + key, kind(v))
            return lambda: kind(qs.value("music/discover_" + key, default, type=kind)), put

        def remastering():
            """Remaster: whether it's on and how strong (the enhancement), and its rules (the music page keeps them)"""
            from .music import enhance, remaster

            def item():
                if w._music is not None:
                    return w._music.player.fx.get(enhance.REMASTER)
                if not qs.value("music/remaster_added", False, type=bool):
                    return enhance.Item(enhance.REMASTER, [60.0])
                return next((x for x in enhance.read_list(str(qs.value("music/fx", "") or "[]")) if x.key == enhance.REMASTER), None)

            def put_on(v):
                f = w.music.player.fx
                if f.get(enhance.REMASTER) is None:
                    if v:
                        f.add(enhance.REMASTER, at=0)
                else:
                    f.set_on(enhance.REMASTER, bool(v))

            def put_strength(v):
                f = w.music.player.fx
                if f.get(enhance.REMASTER) is None:
                    f.add(enhance.REMASTER, at=0)
                f.set_value(enhance.REMASTER, 0, float(v))

            def rules():
                return w._music.remaster_rules if w._music is not None else remaster.read_rules(str(qs.value("music/remaster_rules", "") or ""))

            def put_rule(key, i, v):
                r = dict(rules())
                on, value = r[key]
                r[key] = (bool(v), value) if i == 0 else (on, float(v))
                if w._music is not None:
                    w._music.set_remaster_rules(r)
                else:
                    qs.setValue("music/remaster_rules", remaster.rules_text(r))
            got = {"rm_on": (lambda: bool(item() is not None and item().on), put_on),
                   "rm_strength": (lambda: int(round(item().values[0])) if item() is not None else 60, put_strength)}
            for r in remaster.RULES:
                got["rm_" + r.key + "_on"] = (lambda k=r.key: rules()[k][0], lambda v, k=r.key: put_rule(k, 0, v))
                got["rm_" + r.key] = (lambda k=r.key: int(round(rules()[k][1])), lambda v, k=r.key: put_rule(k, 1, v))
            return got

        def stemming():
            """Stems: the rules (the music page keeps them)"""
            from .music import stems

            def rules():
                return w._music.stems_rules if w._music is not None else stems.read_rules(str(qs.value("music/stems_rules", "") or ""))

            def put_rule(key, i, v):
                r = dict(rules())
                on, value = r[key]
                r[key] = (bool(v), value) if i == 0 else (on, float(v))
                if w._music is not None:
                    w._music.set_stems_rules(r)
                else:
                    qs.setValue("music/stems_rules", stems.rules_text(r))
            got = {}
            for r in stems.RULES:
                got["st_" + r.key + "_on"] = (lambda k=r.key: rules()[k][0], lambda v, k=r.key: put_rule(k, 0, v))
                got["st_" + r.key] = (lambda k=r.key: int(round(rules()[k][1])), lambda v, k=r.key: put_rule(k, 1, v))
            return got

        def book_rule(key, kind):
            from .music import books

            def get():
                r = books.read_rules(str(qs.value("music/book_rules", "") or ""))
                return int(round(r[key])) if kind is int else bool(r[key])

            def put(v):
                r = books.read_rules(str(qs.value("music/book_rules", "") or ""))
                r[key] = kind(v)
                qs.setValue("music/book_rules", books.rules_text(r))
                if w._music is not None:
                    w._music.set_book_rules(r)
            return get, put

        def visual(key, default, kind):
            """the Visuals window's: it takes them at once"""
            def put(v):
                qs.setValue("music/" + key, kind(v))
                if w._music is not None:
                    w._music.visuals_changed()
            return lambda: kind(qs.value("music/" + key, default, type=kind)), put

        def server(key, default, kind):
            """your own server's: the cache takes its size at once"""
            def put(v):
                qs.setValue("servers/" + key, kind(v))
                if w._music is not None:
                    w._music.servers_changed()
            return lambda: kind(qs.value("servers/" + key, default, type=kind)), put

        from .music import folder_zip

        def by(v):
            p = w._music
            if p is not None and "look2" in p.views:
                p.views["look2"].set_by(v)
            else:
                qs.setValue("music/map", v)
        self._use(Values({
            "look": (lambda: w._music.look if w._music is not None else int(qs.value("music/look", 0, type=int)), lambda v: w.music.set_look(v)),
            "now": (lambda: w._music._now_fixed if w._music is not None else int(qs.value("music/now", -1, type=int)), lambda v: w.music.fix_now(v)),
            "map": (lambda: str(qs.value("music/map", "")) or "genre", by),
            "level": kept("level", "auto", str), "target": kept("target", "normal", str), "exclusive": kept("exclusive", False, bool), "crossfeed": kept("crossfeed", 0.0, float),
            "crossfade": kept("crossfade", 0.0, float), "balance": kept("balance", 0.0, float), "mono": kept("mono", 0, int),
            "automix": kept("automix", False, bool), "automix_beats": kept("automix_beats", 16, int),
            "automix_stretch": kept("automix_stretch", 6, int),
            "karaoke": kept("karaoke", 0, int), "karaoke_lo": kept("karaoke_lo", 100, int), "lyrics_tr": kept("lyrics_tr", True, bool),
            "guard": kept("guard", True, bool), "dither": kept("dither", "tpdf", str), "converter": kept("converter", "best", str),
            "follow": kept("follow", True, bool), "dim_db": kept("dim_db", -20.0, float),
            "least_on": rule("least_on", True, bool), "least": rule("least", 59.0, float),
            "alike_on": rule("alike_on", True, bool), "alike": rule("alike", 85, int),
            "gather_on": rule("gather_on", True, bool), "gather": rule("gather", 3, int),
            **{k: copies(k) for k in ("copies_on", "copies_name", "copies_wave", "copies_size")},
            "shuffle_by": (lambda: player().queue.balance if player() is not None else str(qs.value("music/shuffle_by", "songs")),
                           lambda v: player().set_balance(v) if player() is not None else qs.setValue("music/shuffle_by", v)),
            "surprise": (lambda: w._music.surprise_how if w._music is not None else str(qs.value("music/surprise", "week")),
                         lambda v: w._music.set_surprise(v) if w._music is not None else qs.setValue("music/surprise", v)),
            "go_on": (lambda: w._music.go_on_on if w._music is not None else qs.value("music/go_on", False, type=bool),
                      lambda v: w._music.set_go_on(v) if w._music is not None else qs.setValue("music/go_on", bool(v))),
            "discover_on": disc("on", True, bool), "discover_idle": disc("idle", 5, int), "discover_battery": disc("battery", True, bool),
            "titles_on": (lambda: qs.value("music/titles_on", True, type=bool),
                          lambda v: w._music.set_titles(v) if w._music is not None else qs.setValue("music/titles_on", bool(v))),
            "tags_forget_on": (lambda: qs.value("tags/forget_on", False, type=bool), lambda v: qs.setValue("tags/forget_on", bool(v))),
            "tags_forget_days": (lambda: int(qs.value("tags/forget_days", 90, type=int)), lambda v: qs.setValue("tags/forget_days", int(v))),
            "online_mb": (lambda: qs.value("online/mb_on", False, type=bool), lambda v: qs.setValue("online/mb_on", bool(v))),
            "online_ctdb": (lambda: qs.value("online/ctdb_on", False, type=bool), lambda v: qs.setValue("online/ctdb_on", bool(v))),
            "cd_offset": (lambda: int(qs.value("cd/offset", 0, type=int)), lambda v: qs.setValue("cd/offset", int(v))),
            "cd_secure": (lambda: qs.value("cd/secure", True, type=bool), lambda v: qs.setValue("cd/secure", bool(v))),
            "book_m4b": book_rule("m4b", bool), "book_genre": book_rule("genre", bool), "book_folder": book_rule("folder", bool),
            "book_back_on": book_rule("back_on", bool), "book_back": book_rule("back", int),
            "alarm_wake": (lambda: qs.value("music/alarm_wake", False, type=bool),
                           lambda v: (qs.setValue("music/alarm_wake", bool(v)), w.alarms._plan())),
            "alarm_snooze": (lambda: int(qs.value("music/alarm_snooze", 9, type=int)), lambda v: qs.setValue("music/alarm_snooze", int(v))),
            "zip_what": (lambda: folder_zip.what(qs), lambda v: qs.setValue(folder_zip.KEY, v)),
            "milk_change_on": visual("milkdrop_change_on", True, bool), "milk_change": visual("milkdrop_change", 20, int),
            "milk_guard": visual("milkdrop_guard", True, bool),
            "server_keep_on": server("keep_on", True, bool), "server_keep": server("keep_gb", 2, int),
            "server_tell": server("tell_played", True, bool),
            **remastering(),
            **stemming(),
        }))
        self._out_get, self._out_put = kept("output", "", str)
        self._asio_get = {k: kept(k, d, int) for k, d in (("asio_left", 0), ("asio_right", 1), ("asio_buffer", 0))}
        self._asio_seen: dict[str, tuple] = {}
        self._title("Where to look")
        f = Folders("music", "This whole PC (every internal and USB drive)",
                    "Every sound long enough to be music (Short sounds, below), in hidden folders too. What has no album, belongs to a program "
                    "or game and names no artist gets a section of its own, Sounds.", "Leave out programs, games, hidden folders and Windows",
                    self._music_places, lambda folders, whole, leave: w.music.set_sources(folders, whole, leave))
        self._folders.append(f)
        self._box.addWidget(f)
        self._note("Looking for music only reads files. They're changed only when you save in the tag editor, and never moved or uploaded.")
        self._button(("Look for new music now", lambda: w.music.rescan()), ("Read all tags again", lambda: w.music.rescan(True)))
        self._title("Short sounds", "A sound file shorter than this isn't music here: it stays out of the library, wherever it is.")
        self._linked(self._check("least_on", "Leave out short sounds", "Off: sounds of any length count. On a scan of the whole PC, short "
                                                                      "ones without an album then go to Sounds."), self._slider("least", "Shorter than", 5, 300, " s"))
        self._title("Alike names", "Albums and folders whose names are at least this alike become one, in every look: the same song in "
                                   "several game folders, an album under two spellings.")
        self._linked(self._check("alike_on", "Put alike names together", "Off: every album and folder stays as it's named."),
                     self._slider("alike", "How alike", 60, 100, " %"))
        self._title("Lone songs", "An album with fewer songs than this isn't one of its own: its songs join the others from where they came "
                                  "from, the nearest folder above them with enough of them (osu!'s Songs folder, a game's soundtrack). That "
                                  "folder is then shown with its songs only, not the hundreds of folders in it. What nothing gathers is Singles.")
        self._linked(self._check("gather_on", "Group lone songs by where they came from", "Off: every album and folder is shown, however few "
                                                                                          "songs are in it."),
                     self._slider("gather", "Albums smaller than", 2, 20, " songs"))
        self._title("Songs that are here twice", "A song found more than once, 1:1, is listed once: the better copy (lossless, then "
                                                 "more bits, a higher rate), with a +1 beside it that shows the others under it. They play, "
                                                 "queue and have the same menu as any song. Albums and lists that play on take the one "
                                                 "listed. Not among Duplicates, nor in a playlist you made.")
        on = self._check("copies_on", "List each song once", "Off: every copy is listed, as it was.")
        for key, text, note in (("copies_name", "The very same title by the same artist", "Letter case aside. A live or remastered "
                                                                                         "version is called otherwise, and stays apart."),
                                ("copies_wave", "The very same waveform", "Known once both have been played or worked out."),
                                ("copies_size", "The same length and file size", "The same file in two places.")):
            self._linked(on, self._check(key, text, note))
        self._title("Works from titles", "A song that names a composer but no work, and is called like “Symphony No. 5 in C minor, Op. 67: "
                                         "I. Allegro con brio”, belongs to that work, as its first movement, under Works.")
        self._check("titles_on", "Take the work from such titles", "Off: only what the files' tags say makes a work.")
        self._title("Tempo, key and likeness", "Lyrelight listens to each song once, on this PC, for its tempo and beats, its key, how "
                                               "lively it is and what it sounds like: for song radio, AutoMix, the BPM and Key columns and the map "
                                               "from calm to lively. It works at low priority and stops as soon as you use the PC.")
        self._linked(self._check("discover_on", "Work out the library while the PC is idle", "Off: only the song playing and the next are "
                                                                                              "worked out."),
                     self._slider("discover_idle", "Idle for", 1, 60, " min"))
        self._check("discover_battery", "Not on battery", "A laptop on battery waits until it's plugged in.")
        self.discover_state = QLabel("")
        self.discover_state.setWordWrap(True)
        self.discover_state.setAccessibleName("Songs worked out")
        self._box.addWidget(self.discover_state)
        self._discover_buttons = self._button(("Work them all out now", self._discover_all))
        self._discover_shown()
        if w._music is not None:
            w._music.discoverChanged.connect(self._discover_shown)
        self._title("Tag changes", "Every change saved in the tag editor (Ctrl+Shift+T, or Edit tags on songs you right-click) can be undone "
                                   "to the byte, also after a restart. What that takes is kept on this PC: little for most changes, more where "
                                   "a cover was replaced.")
        self._linked(self._check("tags_forget_on", "Let go of the way back for old changes", "Off: every change can be undone, however old."),
                     self._slider("tags_forget_days", "Older than", 7, 365, " days"))
        self._button(("Edit tags…", lambda: w.music.show_tags()))
        self._title("Audiobooks", "Kept apart from the songs, in the Audiobooks window (Music → Audiobooks, Ctrl+Shift+B): never "
                                  "among albums, shuffles or song radio. Each goes on where it was left, at a speed of its own. What's an "
                                  "audiobook, from the folders music is looked for in:")
        self._check("book_m4b", "Files ending in .m4b")
        self._check("book_genre", "Songs whose genre is Audiobook", "In other languages too: Hörbuch, livre audio, audiolibro, luisterboek…")
        self._check("book_folder", "Everything in a folder called Audiobooks")
        self._note("A folder can be made one, or not one, whatever these say: right-click a song and choose This is an audiobook, or "
                   "Not an audiobook in the Audiobooks window.", 0)
        self._linked(self._check("book_back_on", "Go back a little when a book goes on", "So the sentence it stopped in is heard again. "
                                                                                         "Off: it goes on exactly where it was left."),
                     self._slider("book_back", "Go back", 1, 60, " s"))
        self._button(("Audiobooks…", lambda: w.music.show_books()))
        self._title("Alarm clock", "Music at a time you choose, once or on chosen days, rising gently from silence (Music → Alarm "
                                   "clock). Alarms ring while Lyrelight is running, in the notification area too. The sleep timer is "
                                   "in the sound menu: it fades the music out and pauses it.")
        self._check("alarm_wake", "Wake the PC from sleep for an alarm", "Where Windows allows wake timers (Power Options). The PC "
                                                                          "stays on afterwards. Off: an alarm rings only if the PC is awake.")
        self._slider("alarm_snooze", "Snooze for", 1, 30, " min")
        self._button(("Alarm clock…", lambda: w.music.show_alarms()))
        self._title("Copy to a phone or USB", "Songs, liked songs and playlists onto a USB drive, a memory card, a phone or any "
                                              "folder (Music → Copy to a phone or USB, or right-click songs): as they are where "
                                              "it plays them, converted where it doesn't. Nothing is copied twice, every copy is "
                                              "checked, and only songs Lyrelight copied there are ever removed. What it plays and "
                                              "what the others become are chosen in its window, and kept.")
        self._button(("Copy to a phone or USB…", lambda: w.music.show_carry()))
        self._title("A folder as a zip", "Right-click a folder (in the Library's list of folders, or on the Stage's map) and choose "
                                         "Export as a zip: every song in it and in its subfolders goes into one zip, where you "
                                         "choose, with its subfolders kept. It's made in the background; the folder stays as it is.")
        self._choice("zip_what", *folder_zip.WHAT)
        self._note("As you hear it: each song exported as the Export window is set (format, loudness, enhancements, tags and "
                   "names; Music → Deliver, Ctrl+Shift+X). The files as they are: copied into the zip unchanged, with the covers "
                   "and lyrics beside them.", 0)
        self._button(("Export settings…", lambda: w.music.show_deliver()))
        self._title("Your own server", "Music on your own Jellyfin or OpenSubsonic server (Navidrome, Gonic, Airsonic…), in the Your own "
                                       "server window (Music → Your own server). Nothing is asked of any server until you add one there. "
                                       "Your password isn't kept: the key the server gives for it is, in Windows' Credential Manager. "
                                       "Songs are fetched whole before they play, the next while one plays.")
        self._linked(self._check("server_keep_on", "Keep fetched songs on this PC", "So they play at once next time; the ones played "
                                                                                     "longest ago go first. Off: only the song playing "
                                                                                     "and the next are kept."),
                     self._slider("server_keep", "Up to", 1, 50, " GB"))
        self._check("server_tell", "Tell the server what was played", "A song heard to its half, or for four minutes, counts on the "
                                                                       "server, as in its own apps. It isn't counted here.")
        self._server_buttons = self._button(("Empty what's kept", self._empty_servers), ("Your own server…", lambda: w.music.show_servers()))
        self._servers_shown()
        self._title("Visuals", "Pictures moved by the music, in the Visuals window (Music → Visuals, Ctrl+Shift+V): Bars, Wave, "
                               "Rings and Stereo, and MilkDrop, which draws thousands of presets made by its users over twenty years.")
        self._linked(self._check("milk_change_on", "MilkDrop changes preset by itself", "Off: a preset stays until you choose "
                                                                                       "another (Right arrow)."),
                     self._slider("milk_change", "Every", 5, 120, " s"))
        self._check("milk_guard", "Dim flashing lights in MilkDrop", "Smooths and darkens the picture while much of it flashes. "
                                                                     "Always on when Dim flashing lights is on in Accessibility.")
        self._milk_hidden = self._button(("Bring back hidden presets", self._unhide_presets))
        self._milk_hidden_shown()
        self._button(("Visuals…", lambda: w.music.show_visuals()))
        self._title("Audio CDs", "Played and copied in the Audio CD window (Music → Audio CD). A copy is the disc as it was made: every "
                                 "drive reads a few samples early or late, and that's taken back here.")
        self._slider("cd_offset", "Read offset", -3000, 3000, " samples")
        self._note("Your drive's, if you know it. If not: copy a disc with comparing switched on (Online, below); when it matches "
                   "other people's copies but moved, Lyrelight says by how much and sets it with one click.", 0)
        self._check("cd_secure", "Copy securely", "Every part read twice, with the drive's cache emptied between, and again where the two "
                                                  "differ. Two to three times slower; off: read once.")
        self._button(("Audio CD…", lambda: w.music.show_cd()), ("Convert…", lambda: w.music.show_convert()))
        self._title("Online", "Off until switched on, and then used only when you ask, with Look up online in the tag editor. Lyrelight names "
                              "itself (Lyrelight, its version, its project's page); never you.")
        self._check("online_mb", "Look up albums on MusicBrainz", "The album's name and artist go to musicbrainz.org, once a second at most; "
                                                                   "covers come from the Cover Art Archive. What came back is kept on this PC.")
        self._check("online_ctdb", "Compare copied CDs with the CUETools database", "And find a CD's names there. The disc's table of "
                                                                                     "contents goes to db.cue.tools, nothing else; its "
                                                                                     "contents are public domain.")
        key_row = QHBoxLayout()
        key_lab = QLabel("AcoustID key")
        key_lab.setFixedWidth(self._label_width)
        self.acoustid_key = QLineEdit(str(qs.value("online/acoustid_key", "") or ""))
        self.acoustid_key.setPlaceholderText("Your own key, to recognise songs by their sound")
        self.acoustid_key.setAccessibleName("AcoustID key")
        self.acoustid_key.editingFinished.connect(lambda: qs.setValue("online/acoustid_key", self.acoustid_key.text().strip()))
        key_row.addWidget(key_lab)
        key_row.addWidget(self.acoustid_key, 1)
        self._box.addSpacing(4)
        self._box.addLayout(key_row)
        self._note("With a key, Look up online can also recognise a song by its sound: its fingerprint and length go to acoustid.org. "
                   "AcoustID asks every user for a key of their own from 1 January 2027; one is free at acoustid.org (sign in, then "
                   "register an application: its API key goes here).", 0)
        self._title("Look")
        self._choice("look", (0, "Library"), (1, "Studio"), (2, "Stage"))
        self._title("Now playing")
        self._choice("now", (-1, "As the look"), (0, "Library"), (1, "Studio"), (2, "Stage"))
        self._title("The Stage's map")
        self._choice("map", ("genre", "By genre"), ("folder", "By folder"), ("energy", "From calm to lively"))
        self._title("Where it plays")
        self.music_out = QComboBox()
        self.music_out.setAccessibleName("Where music plays")
        self.music_out.activated.connect(lambda i: (self._out_put(self.music_out.itemData(i)), self._fill_asio()))
        self._box.addWidget(self.music_out)
        self.music_excl = self._check("exclusive", "Exclusive: past Windows' mixer, bit for bit", "Other programs are silent meanwhile.")
        self._asio_box()
        self._check("follow", "The device takes each song's rate", "Exclusive and ASIO. Off: it keeps its own, and songs are converted to it.")
        self._title("The sound's path", "What happens to the music on its way to the device. The Studio look shows it, song by song.")
        self._check("guard", "Peak guard", "On every song: keeps peaks under -0.5 dBFS, whether the song itself goes over or the equalizer, an "
                                           "enhancement or the volume push it over. Where nothing goes over, the sound is left as it is. What it did "
                                           "shows in the sound's path and the monitor section. Off: what goes over is clipped, and counted.")
        self._title("Dither", "For a device that takes fewer than 32 bits, once the sound has been changed. Shaped: its noise is moved away "
                              "from 1-6 kHz, where hearing is keenest.")
        self._choice("dither", ("none", "None"), ("tpdf", "TPDF"), ("shaped", "Shaped"))
        self._title("Converter", "When a song's rate isn't the device's.")
        self._choice("converter", ("quick", "FFmpeg's own"), ("good", "soxr, 20 bits"), ("best", "soxr, 28 bits"), ("finest", "soxr, 33 bits"))
        self._title("Monitor section", "The level in dB, calibrated with pink noise; dim; mono, the sides or one side alone. For listening "
                                       "only: the meters show the music as it is. Ctrl+Shift+M.")
        self._choice("dim_db", (-10.0, "Dim by 10 dB"), (-15.0, "15 dB"), (-20.0, "20 dB"), (-30.0, "30 dB"))
        self._button(("Monitor section…", lambda: w.music.show_monitor()))
        self._title("Even volume", "Every song as loud as the others, as Spotify does it, so the volume stays where you put it: by what "
                                   "was measured on this PC (ITU-R BS.1770) or ReplayGain tags. By itself: an album that plays through keeps "
                                   "its quiet songs quiet; anything else is evened song by song.")
        self._choice("level", ("off", "Off"), ("auto", "By itself"), ("song", "Song by song"), ("album", "Album by album"))
        self._title("Volume level", "Loud: −11 LUFS, with the peak guard catching what goes over, as Spotify's Loud has a limiter. "
                                    "Normal: −14 LUFS, Spotify's own. Quiet: −19 LUFS, for a quiet room. Normal and Quiet lift a soft song only "
                                    "as far as its highest peak stays 1 dB below full scale; so does Loud with the peak guard off.")
        self._choice("target", ("loud", "Loud"), ("normal", "Normal"), ("quiet", "Quiet"))
        self._title("Headphones", "Crossfeed lets a little of each side reach the other ear.")
        self._choice("crossfeed", (0.0, "Off"), (.3, "A little"), (.6, "Medium"), (1.0, "Strong"))
        self._title("Shuffle", "Ctrl+Shift+H shuffles what's still to come. Right-click a shuffle button for more: every song on this "
                               "PC, chosen albums, or within chosen artists, genres, folders, playlists or decades.")
        self._choice("shuffle_by", ("songs", "By song"), ("albums", "By album, its songs in order"), ("artists", "By artist, each as often"))
        self._button(("Shuffle every song", lambda: w.music.shuffle_everything()), ("Shuffle chosen albums…", lambda: w.music.pick_to_shuffle("albums")),
                     ("Shuffle within…", lambda: w.music.pick_to_shuffle("artists")))
        self._title("Surprise me", "Ctrl+Shift+J, or a shuffle button's right-click menu, or the icon by the clock: one song from anywhere "
                                   "on this PC, played now. Where none is left that way, the next looser way.")
        from .music.shuffles import SURPRISE
        self._choice("surprise", *SURPRISE)
        self._button(("Surprise me", lambda: w.music.surprise()))
        self._title("When the queue ends")
        self._check("go_on", "Go on with songs like the last ones", "From your own music, by what was worked out on this PC (Tempo, key "
                                                                     "and likeness, under Music). A song radio always goes on.")
        self._title("Songs overlap")
        self._choice("crossfade", (0.0, "Off"), (2.0, "2 s"), (4.0, "4 s"), (6.0, "6 s"), (8.0, "8 s"), (12.0, "12 s"))
        self._title("AutoMix", "One song into the next on the beat, from tempo and beats worked out on this PC: the next song as it is, "
                               "the one going out a little faster or slower to meet it. Not within an album, and not where the beats "
                               "don't hold steady: then the usual change.")
        self._check("automix", "Songs into each other on the beat")
        self._choice("automix_beats", (8, "Over 2 bars"), (16, "4 bars"), (32, "8 bars"))
        self._choice("automix_stretch", (0, "Tempo as it is"), (2, "Changed up to 2 %"), (4, "4 %"), (6, "6 %"), (8, "8 %"))
        self._title("Lyrics by listening", "Right-click the lyrics, or songs: Lyrelight listens on this PC and writes the words, or times "
                                           "the lyrics there are, as a draft kept apart from the song; and a translation line in English. "
                                           "The speech models are the ones captions use.")
        self._check("lyrics_tr", "Show the translation line under the lyrics")
        self._title("Karaoke", "The voice turned down: what's in the middle of the stereo, between the crossover and 8 kHz, so a "
                               "voice that isn't in the middle stays, and what else is there goes down a little too. Off: bit for bit. "
                               "Also in the lyrics' menu.")
        self._choice("karaoke", (0, "Off"), (50, "Voice half as loud"), (80, "Much quieter"), (100, "As low as it goes"))
        self._choice("karaoke_lo", (80, "Low voices too (some bass goes)"), (100, "Most voices"), (150, "All the bass kept"))
        self._title("Balance")
        self._choice("balance", (-1.0, "Left"), (-.3, "A little left"), (0.0, "Middle"), (.3, "A little right"), (1.0, "Right"))
        self._title("Channels")
        self._choice("mono", (0, "Stereo"), (1, "Mono"), (2, "Left and right exchanged"))
        self._title("Remaster", "Lyrelight listens to each song once, on this PC, for damage and faults of sound, and the Remaster "
                                "enhancement mends only what it finds: a song without any plays untouched, bit for bit. It never makes a song "
                                "louder (Even volume sees to that). The song playing and the next are looked at at once; the library's "
                                "while the PC is idle, with Tempo, key and likeness.")
        from .music.remaster import RULES
        on = self._check("rm_on", "Remaster songs as they play", "Also in the enhancements (E), as Remaster, under Repair.")
        self._linked(on, self._slider("rm_strength", "Strength", 0, 100, " %", 5))
        units = {"a minute": "/min", "% of the song": " %", "dB": " dB"}
        for r in RULES:
            self._linked(self._check("rm_" + r.key + "_on", r.name, r.text),
                         self._slider("rm_" + r.key, "From", int(r.low), int(r.high), units.get(r.unit, ""), max(1, int(r.step))))
        from .music import stems
        self._title("Stems", "The Stems enhancements (in the enhancements, under Stems: Stems, No vocals, Vocals alone, No drums, "
                             "No bass) split each song into vocals, drums, bass and the rest with Demucs, on this PC, and play each "
                             "as loud as they're set. A song is split once and its stems are kept: a 4-minute song takes about a "
                             "minute with half the processor, and 1 GB of memory meanwhile. Until its stems are there, a song plays "
                             "as it is.")
        units = {"min": " min", "GB": " GB", "threads": ""}
        for r in stems.RULES:
            if r.unit == "":
                self._check("st_" + r.key + "_on", r.name, r.text)
            elif r.switch:
                self._linked(self._check("st_" + r.key + "_on", r.name, r.text),
                             self._slider("st_" + r.key, "Up to", int(r.low), int(r.high), units.get(r.unit, ""), max(1, int(r.step))))
            else:
                self._box.addSpacing(5)
                self._note(f"{r.name}: {r.text[0].lower()}{r.text[1:]}")
                self._slider("st_" + r.key, "Threads", int(r.low), int(r.high), units.get(r.unit, ""), max(1, int(r.step)))
        self.stems_state = QLabel("")
        self.stems_state.setWordWrap(True)
        self.stems_state.setAccessibleName("Stems kept")
        self._box.addSpacing(4)
        self._box.addWidget(self.stems_state)
        self._button(("Stems enhancements…", self._music_fx), ("Forget the stems kept…", self._forget_stems))
        self._stems_shown()
        if w._music is not None:
            w._music.stemsChanged.connect(self._stems_shown)
        from .music.enhance import ALL as every
        self._title("Sound enhancements", f"{len(every)} of them, in sets. Also with E on the Music tab.")
        self._button(("Sound enhancements…", self._music_fx), ("Equalizer…", w.show_equalizer),
                     ("Parametric filters from a file…", lambda: w.music.load_filters()))

    def _linked(self, check: QCheckBox, slider):
        """A slider that counts only while its check box is on"""
        check.toggled.connect(slider.setEnabled)
        self._sync.append(lambda: slider.setEnabled(check.isChecked()))

    def _asio_box(self):
        """ASIO's own settings, shown when an ASIO driver is chosen above"""
        box = self.asio_box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(22, 2, 0, 2)
        lay.setSpacing(5)
        self.asio_pair, self.asio_size = QComboBox(), QComboBox()
        for text, c in (("Outputs", self.asio_pair), ("Buffer", self.asio_size)):
            row = QHBoxLayout()
            lab = QLabel(text)
            lab.setFixedWidth(self._label_width)
            c.setAccessibleName(f"ASIO: {text.lower()}")
            row.addWidget(lab)
            row.addWidget(c, 1)
            lay.addLayout(row)
        self.asio_pair.activated.connect(lambda i: self._asio_put(self.asio_pair.itemData(i)))
        self.asio_size.activated.connect(lambda i: self._asio_get["asio_buffer"][1](self.asio_size.itemData(i)))
        self.asio_note = QLabel("")
        self.asio_note.setProperty("dim", True)
        self.asio_note.setWordWrap(True)
        lay.addWidget(self.asio_note)
        row = QHBoxLayout()
        for text, slot in (("The driver's own settings…", self._asio_panel), ("Ask the driver again", lambda: self._fill_asio(True))):
            b = QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        box.hide()
        self._box.addWidget(box)

    def _asio_put(self, pair):
        """a pair of outputs is kept in the list as left * 1000 + right (a combo box can't find tuples)"""
        if pair is not None:
            left, right = divmod(int(pair), 1000)
            self._asio_get["asio_left"][1](left)
            self._asio_get["asio_right"][1](right)

    def _asio_driver(self, name: str, again: bool = False):
        """what the driver says of itself (loading it, once), and why not"""
        p = self.w._music.player if self.w._music is not None else None
        if p is not None:
            return p.driver(name, "again" if again else True), p.driver_errors.get(name, "")
        if again or name not in self._asio_seen:
            from .music import engine
            self._asio_seen[name] = (engine.asio_info(name), engine.asio_error)
        return self._asio_seen[name]

    def _asio_panel(self):
        from .music import engine
        name = self._out_get()[5:]
        err = engine.asio_panel(name) if name else "No ASIO driver is chosen."
        self.asio_note.setText(err or "The driver's settings are open. If they change the buffer, press \"Ask the driver again\".")

    def _fill_asio(self, again: bool = False):
        out = self._out_get()
        asio = out[5:] if out.startswith("asio:") else ""
        self.asio_box.setVisible(bool(asio))
        self.music_excl.setEnabled(not asio)
        if not asio:
            return
        d, err = self._asio_driver(asio, again)
        lr = self._asio_get["asio_left"][0]() * 1000 + self._asio_get["asio_right"][0]()
        buf = self._asio_get["asio_buffer"][0]()
        for c in (self.asio_pair, self.asio_size):
            c.blockSignals(True)
            c.clear()
        if d is None:
            self.asio_note.setText(err or "The driver didn't answer.")
        else:
            o = d.outputs
            pairs = [(i * 1001 + 1, f"{i + 1} + {i + 2}: {o[i]} / {o[i + 1]}") for i in range(0, len(o) - 1, 2)]
            if len(o) % 2:
                pairs.append(((len(o) - 1) * 1001, f"{len(o)}: {o[-1]} (both mixed)"))
            for v, t in pairs:
                self.asio_pair.addItem(t, v)
            self.asio_pair.setCurrentIndex(max(0, self.asio_pair.findData(lr)))
            rate = d.rate or 48000
            ms = lambda f: f"{f / rate * 1000:.1f} ms"
            self.asio_size.addItem(f"The driver's choice: {d.preferred} frames ({ms(d.preferred)})", 0)
            for f in d.sizes():
                self.asio_size.addItem(f"{f} frames ({ms(f)})", f)
            self.asio_size.setCurrentIndex(max(0, self.asio_size.findData(buf)))
            p = self.w._music.player if self.w._music is not None else None
            s = p.state if p is not None else None
            from .music import engine
            if s is not None and s.kind == engine.ASIO and s.out_rate:
                now = f"Playing now: {p.delay_text(s)}, the driver's figure for its output with the peak guard's look-ahead"
            else:
                now = f"The driver says {d.out_latency} frames for its output ({ms(d.out_latency)} at {rate / 1000:g} kHz)"
            kinds = engine.ASIO_TYPES.get(d.kind, str(d.kind))
            self.asio_note.setText(f"{d.name}: {len(o)} outputs, {kinds} samples, {', '.join(f'{r / 1000:g}' for r in d.rates)} kHz. {now}. "
                                   "Other programs may be silent while it plays.")
        for c in (self.asio_pair, self.asio_size):
            c.blockSignals(False)

    def _discover_all(self):
        m = self.w.music
        m.discover_all(not m.discover_now)
        self._discover_shown()

    def _milk_hidden_shown(self):
        v = self.w.qs.value("music/milkdrop_hidden", [])
        n = len([v] if isinstance(v, str) and v else v or [])
        b = self._milk_hidden[0]
        b.setText(f"Bring back hidden presets ({n})" if n else "Bring back hidden presets")
        b.setEnabled(n > 0)
        b.setToolTip("MilkDrop presets you chose Not this one for")

    def _unhide_presets(self):
        self.w.qs.setValue("music/milkdrop_hidden", [])
        if self.w._music is not None:
            self.w._music.visuals_changed()
        self._milk_hidden_shown()

    def _server_folders(self) -> list[str]:
        from . import paths
        return [str(paths.cache_dir() / "server"), str(paths.cache_dir() / "server-covers")]

    def _servers_shown(self):
        n = 0
        for d in self._server_folders():
            try:
                n += sum(e.stat().st_size for e in os.scandir(d) if e.is_file())
            except OSError:
                pass
        b = self._server_buttons[0]
        b.setText(f"Empty what's kept ({n / 1e9:.1f} GB)" if n >= 1e8 else f"Empty what's kept ({n / 1e6:.0f} MB)" if n else "Empty what's kept")
        b.setEnabled(n > 0)
        b.setToolTip("The servers' songs and pictures kept on this PC; nothing on a server changes")

    def _empty_servers(self):
        m = self.w._music
        if m is not None and m.server_cache is not None:
            m.server_cache.clear()
        for d in self._server_folders():
            try:
                for e in os.scandir(d):
                    try:
                        os.remove(e.path)
                    except OSError:
                        pass          # the song playing stays
            except OSError:
                pass
        self._servers_shown()

    def _discover_shown(self):
        m = self.w._music
        try:
            if m is None:
                self.discover_state.setText("")
                return
            done, songs = m.lib.analysed()
            text = f"{done:,} of {songs:,} songs worked out." if songs else "No songs yet."
            if m.discover_now:
                text += " Working them all out now…"
            self.discover_state.setText(text)
            b = self._discover_buttons[0] if self._discover_buttons else None
            if b is not None:
                b.setText("Stop working them out" if m.discover_now else "Work them all out now")
                b.setEnabled(m.discover_now or done < songs)
        except RuntimeError:
            pass

    def _stems_shown(self):
        from .music import stems
        try:
            if not stems.available():
                self.stems_state.setText("Stems aren't part of this copy of Lyrelight.")
                return
            n, size = stems.kept()
            self.stems_state.setText(f"Kept: the stems of {n:,} song{'s' if n != 1 else ''}, {size / 1024 ** 2:,.0f} MB." if n else
                                     "No stems are kept yet.")
        except RuntimeError:
            pass

    def _forget_stems(self):
        from .music import stems
        n, size = stems.kept()
        if not n:
            self._stems_shown()
            return
        if QMessageBox.question(self, "Forget the stems kept",
                                f"Forget the stems of {n:,} song{'s' if n != 1 else ''} ({size / 1024 ** 2:,.0f} MB)? A song is split "
                                "again when its stems are wanted. Those of the song playing and the next stay.") != QMessageBox.Yes:
            return
        m = self.w._music
        m.forget_stems() if m is not None else stems.forget_all()
        self._stems_shown()

    def _music_places(self):
        qs, p = self.w.qs, self.w._music
        if p is not None:
            return p.folders, p.whole_pc, p.leave_out
        import json
        v = qs.value("music/folders", None)
        try:
            folders = [str(x) for x in json.loads(v)] if isinstance(v, str) else []
        except ValueError:
            folders = []
        if v is None:
            from PySide6.QtCore import QStandardPaths
            m = QStandardPaths.writableLocation(QStandardPaths.MusicLocation)
            folders = [os.path.normpath(m)] if m and os.path.isdir(m) else []
        return folders, bool(qs.value("music/whole_pc", False, type=bool)), bool(qs.value("music/leave", False, type=bool))

    def _music_fx(self):
        self.w.show_music()
        p = self.w.music
        if p.fxpanel is None or not p.fxpanel.is_open:
            p.toggle_fx()
        self.w.raise_()
        self.w.activateWindow()

    def _browser(self):
        w = self.w
        lib = w.browser.library
        self._use(Values({"size": (lambda: w.browser.zoom.value(), lambda v: w.browser.zoom.setValue(int(v)))}))
        self._title("Where to look")
        f = Folders("videos", "This whole PC (every internal and USB drive)",
                    "Skips Windows and hidden folders, and videos that belong to a program or game (cutscenes, tutorials).",
                    "Include videos inside programs and games", lambda: (list(lib.folders), lib.whole_pc, lib.programs),
                    lambda folders, whole, programs: lib.set_sources(folders, whole, True, programs))
        self._folders.append(f)
        self._box.addWidget(f)
        self._button(("Look for new videos now", w.browser.rescan))
        self._title("Pictures of the videos")
        self._slider("size", "Size", 150, 420, " px", 10)

    def _saver(self):
        s = self.w.saver
        self._use(Values({
            "on": (lambda: s.on, lambda v: s.set("on", v)),
            "wait": (lambda: s.wait, lambda v: s.set("wait", float(v))),
            "paused": (lambda: s.paused, lambda v: s.set("paused", v)),
            "fill": (lambda: s.fill, lambda v: s.set("fill", v)),
        }))
        self._title("Starting by itself", "When nothing plays, Lyrelight is the window you chose last, and no other program's window is "
                                          "above it on that monitor. On the Stage also while music plays.")
        self._check("on", "Start the screen saver by itself")
        self._choice("wait", *((float(m), "30 s" if m < 1 else f"{m:g} min") for m in saver.WAITS))
        self._check("paused", f"Also after {saver.PAUSED_WAIT:.0f} minutes of pause")
        self._title("Screen")
        self._check("fill", "Fill the whole screen", "The window goes back to its size afterwards.")
        self._button(("Start it now (Shift+S)", self._saver_now))

    def _saver_now(self):
        self.close()
        QTimer.singleShot(200, self.w.toggle_saver)

    # ---------------------------------------------------------------- lists from outside
    def _fill_devices(self):
        if hasattr(self, "device"):
            EnhancePanel.set_devices(self, self.w.viewer.prop("audio-device-list") or [], self.e["device"])
        if hasattr(self, "music_out"):
            from .music import engine
            try:
                devs = engine.devices()
            except Exception:
                devs = []
            now = self._out_get()
            c = self.music_out
            c.blockSignals(True)
            c.clear()
            c.addItem("Windows' usual device", "")
            for d in devs:
                c.addItem(d.name, d.id)
            try:
                drivers = engine.asio_drivers()
            except Exception:
                drivers = []
            for name, desc in drivers:
                c.addItem(f"ASIO: {desc}", "asio:" + name)
            if now.startswith("asio:") and c.findData(now) < 0:
                c.addItem(f"ASIO: {now[5:]} (not installed now)", now)
            c.setCurrentIndex(max(0, c.findData(now)))
            c.blockSignals(False)
            self._fill_asio()

    def closeEvent(self, e):
        if self.search.text():
            self.search.clear()
        super().closeEvent(e)


__all__ = ["SettingsDialog", "QMessageBox"]
