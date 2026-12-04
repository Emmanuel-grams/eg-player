"""Lyrelight's looks: Dark (Resolve-inspired, the first), Light and high contrast; Fusion palette, stylesheet and icon-font
helpers.

The colours are this module's names (BG, PANEL, TEXT…), read as theme.NAME when something is drawn or styled, so a change
of look reaches whatever is drawn again. Style sheets made with colours in them go through styled(), which makes them again
after a change; other things that keep a colour listen to `notifier.changed`.

What shows a picture keeps its own dark colours in every look: the video and what lies over it, the screen saver, the Stage,
Now playing, Visuals, covers, and the displays of meters and analyzers, whose colours are made for a dark screen."""
from __future__ import annotations

import ctypes
import functools
import sys
import weakref
import winreg

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionToolButton, QStylePainter, QToolButton, QTreeWidget

BG = "#151517"           # the frame: tabs, status bar, dialogs
PANEL = "#1d1d20"        # side panels
PANEL_2 = "#242428"      # raised: menus, tooltips, buttons; hover
FIELD = "#111113"        # where things are typed or listed
LINE = "#26262a"         # hairlines between areas
BORDER = "#2f2f34"       # around controls
BORDER_HOVER = "#4a4a52"
PRESSED = "#2e2e34"
TRACK = "#34343a"        # slider grooves
SOFT = "#3a2a22"         # the accent at about 16 %: what is chosen
TEXT = "#d8d8dc"
TEXT_DIM = "#96969f"     # 5:1 on raised
DISABLED = "#5a5a60"
ACCENT = "#ff7a3d"
ON_ACCENT = "#141414"
ACCENT_2 = "#3d8bff"
PLAYHEAD = "#ff4d3d"
HOVER = "#242428"        # under the pointer: the raised colour in Dark, a shade over anything in Light
FOCUS = "#f4f4f6"        # the ring around what the keyboard is on
KNOB = "#e6e6ea"         # a slider's handle, and under the pointer
KNOB_HOVER = "#ffffff"
SCROLL = "#32d8d8dc"     # a scroll bar's handle (#AARRGGBB), and under the pointer
SCROLL_HOVER = "#5cd8d8dc"
BOX_EDGE = "#5c5c64"     # the edge of a check box; of a radio button
RING_EDGE = "#66666e"
BRIGHT = "#f0f0f0"       # the brightest text: time codes
ACCENT_TEXT = "#ff7a3d"  # words in the accent's colour, readable on the panels
ACCENT_HOVER = "#ff8f5c"
ACCENT_DOWN = "#e86a30"
SELECT = "#3a2419"       # a chosen row in the music player, and its words
SELECT_TEXT = "#ff9a68"
GOOD, WARN, BAD, INFO = "#56c28a", "#f0b13c", "#ff6b5e", "#5b9dff"
GRID = "#55555e"         # lines of a graph that isn't a display: the zero line, a dashed guide
OFF = "#4a4a52"          # a switch that's off; a star not given
WELL = "#101012"         # the face of a meter or a waveform: a display (it stays dark in Light)
VIDEO_CLIP = "#3b5f9a"
AUDIO_CLIP = "#2f7d56"
HIGH = False  # high contrast
LIGHT = False  # the Light look (high contrast wins over it)
_NAMES = ("BG", "PANEL", "PANEL_2", "FIELD", "LINE", "BORDER", "BORDER_HOVER", "PRESSED", "TRACK", "SOFT", "TEXT", "TEXT_DIM",
          "DISABLED", "ACCENT", "ON_ACCENT", "ACCENT_2", "PLAYHEAD", "HOVER", "FOCUS", "KNOB", "KNOB_HOVER", "SCROLL",
          "SCROLL_HOVER", "BOX_EDGE", "RING_EDGE", "BRIGHT", "ACCENT_TEXT", "ACCENT_HOVER", "ACCENT_DOWN", "SELECT",
          "SELECT_TEXT", "GOOD", "WARN", "BAD", "INFO", "GRID", "OFF", "WELL")
_NORMAL = {k: globals()[k] for k in _NAMES}
# The EG family's Light: a soft grey frame around white working areas. Derived colours worked out as the EG tokens say: the
# accent darkened ×1.08, words in it darkened until 4.5:1 on the frame, status colours until 4.5:1 on the frame.
_LIGHT = {"BG": "#eeeef1", "PANEL": "#f6f6f8", "PANEL_2": "#ffffff", "FIELD": "#ffffff", "LINE": "#e0e0e5", "BORDER": "#d0d0d7",
          "BORDER_HOVER": "#a9a9af", "PRESSED": "#18000000", "TRACK": "#d3d3d6", "SOFT": "#fce8df", "TEXT": "#1d1d22",
          "TEXT_DIM": "#5a5a64", "DISABLED": "#a3a3ab", "ACCENT": "#ec7138", "ON_ACCENT": "#141414", "ACCENT_2": "#1a66d0",
          "PLAYHEAD": "#e0392b", "HOVER": "#0d000000", "FOCUS": "#1d1d22", "KNOB": "#ffffff", "KNOB_HOVER": "#ffffff",
          "SCROLL": "#2e1d1d22", "SCROLL_HOVER": "#571d1d22", "BOX_EDGE": "#8a8a94", "RING_EDGE": "#8a8a94", "BRIGHT": "#1d1d22",
          "ACCENT_TEXT": "#a14d26", "ACCENT_HOVER": "#db6934", "ACCENT_DOWN": "#c95c2c", "SELECT": "#fce8df",
          "SELECT_TEXT": "#a14d26", "GOOD": "#1c7b4a", "WARN": "#985b00", "BAD": "#c73325", "INFO": "#1a66d0", "GRID": "#b4b4bc",
          "OFF": "#c4c4cc", "WELL": "#101012"}
_HIGH = {"BG": "#000000", "PANEL": "#000000", "PANEL_2": "#1c1c1c", "FIELD": "#000000", "LINE": "#d0d0d0", "BORDER": "#d0d0d0",
         "BORDER_HOVER": "#ffffff", "PRESSED": "#1c1c1c", "TRACK": "#808080", "SOFT": "#000000", "TEXT": "#ffffff",
         "TEXT_DIM": "#f0f0f0", "DISABLED": "#a0a0a0", "ACCENT": "#ffd400", "ON_ACCENT": "#000000", "ACCENT_2": "#6ec6ff",
         "PLAYHEAD": "#ffd400", "HOVER": "#1c1c1c", "FOCUS": "#ffd400", "KNOB": "#ffffff", "KNOB_HOVER": "#ffffff",
         "SCROLL": "#ffffff", "SCROLL_HOVER": "#ffd400", "BOX_EDGE": "#ffffff", "RING_EDGE": "#ffffff", "BRIGHT": "#ffffff",
         "ACCENT_TEXT": "#ffd400", "ACCENT_HOVER": "#ffe14d", "ACCENT_DOWN": "#e6bf00",
         # as high contrast had them before these were names
         "SELECT": "#3a2419", "SELECT_TEXT": "#ff9a68", "GOOD": "#56c28a", "WARN": "#f0b13c", "BAD": "#ff6b5e", "INFO": "#5b9dff",
         "GRID": "#55555e", "OFF": "#4a4a52", "WELL": "#101012"}
# The EG family's other two dark looks: Graphite, a softer grey for those who find near-black hard on the eyes, and Midnight,
# true black for OLED screens. Surfaces and words are the EG tokens'; the rest is worked out from them with the same blends
# that give Dark's (an edge is text over the panel at 34 %, and so on), the accent's words lightened in Graphite to stay
# 4.5:1 on what is chosen, and the edges of check boxes kept 3:1.
_GRAPHITE = {**_NORMAL, "BG": "#24252a", "PANEL": "#292a30", "PANEL_2": "#34353c", "FIELD": "#1f2024", "LINE": "#36373e",
             "BORDER": "#45464f", "BORDER_HOVER": "#5f6068", "PRESSED": "#3e3f46", "TRACK": "#404147", "SOFT": "#473532",
             "TEXT": "#e9e9ee", "TEXT_DIM": "#adaeb8", "DISABLED": "#696a6f", "HOVER": "#34353c", "SCROLL": "#32e9e9ee",
             "SCROLL_HOVER": "#5ce9e9ee", "BOX_EDGE": "#74747b", "RING_EDGE": "#7e7e85", "SELECT": "#452f28", "GRID": "#636369",
             "OFF": "#57585e", "ACCENT_TEXT": "#ff8450", "ACCENT_2": "#5b9dff", "WELL": "#1c1d21"}
_MIDNIGHT = {**_NORMAL, "BG": "#000000", "PANEL": "#08080a", "PANEL_2": "#17171a", "FIELD": "#0c0c0e", "LINE": "#1b1b1f",
             "BORDER": "#2b2b31", "BORDER_HOVER": "#47474c", "PRESSED": "#222225", "TRACK": "#212123", "SOFT": "#321b13",
             "DISABLED": "#4c4c4d", "HOVER": "#17171a", "BOX_EDGE": "#606068", "RING_EDGE": "#6a6a72", "SELECT": "#351f16",
             "GRID": "#464649", "OFF": "#3a3a3c", "WELL": "#000000"}
_SETS = {"dark": _NORMAL, "graphite": _GRAPHITE, "midnight": _MIDNIGHT, "light": _LIGHT}
_OWN = {k: frozenset(v.values()) for k, v in _SETS.items()}
LOOK = "dark"  # which of them is in use (high contrast goes over it)

# Which look: one of _SETS, or "system" (as Windows' apps are: Light or Dark). Settings → General → Theme; View → Theme.
KEY = "view/theme"
LOOKS = (("dark", "Dark"), ("graphite", "Graphite"), ("midnight", "Midnight"), ("light", "Light"), ("system", "Same as Windows"))


class _Notifier(QObject):
    changed = Signal()     # the look changed: whatever keeps a colour of its own takes it again


notifier = _Notifier()
_styled: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def styled(widget, make) -> None:
    """widget.setStyleSheet(make()), now and again after every change of look; make() reads the colours as theme.NAME"""
    _styled[widget] = make
    widget.setStyleSheet(make())


def windows_light() -> bool:
    """Whether Windows' apps are light (Settings → Personalization → Colors → Choose your mode)"""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return bool(winreg.QueryValueEx(k, "AppsUseLightTheme")[0])
    except OSError:
        return False


def wanted(qs) -> str:
    v = str(qs.value(KEY, "dark"))
    return v if v in dict(LOOKS) else "dark"


def light_wanted(qs) -> bool:
    look = wanted(qs)
    return look == "light" or (look == "system" and windows_light())


def look_wanted(qs) -> str:
    """The colours wanted (one of _SETS): Same as Windows is Light or Dark, as Windows' apps are"""
    look = wanted(qs)
    if look == "system":
        return "light" if windows_light() else "dark"
    return look

# Segoe Fluent Icons (Win 11) / Segoe MDL2 Assets (Win 10) share these code points.
ICONS = {
    "play": "", "pause": "",
    "step_back": "", "step_fwd": "", "volume": "", "mute": "",
    "fullscreen": "", "unfullscreen": "", "zoom_in": "", "zoom_out": "",
    "camera": "", "cut": "", "delete": "", "undo": "", "redo": "",
    "export": "", "save": "", "open": "", "folder": "", "loop": "",
    "fit": "", "info": "", "add": "", "edit": "", "settings": "",
    "video": "", "grid": "", "pixel": "", "append": "", "insert": "",
    "speed": "", "mark_in": "", "mark_out": "", "playlist": "",
    "cloud": "", "broken": "", "library": "", "check": "",
    "close": "", "shuffle": "", "repeat": "", "repeat_one": "", "movie": "",
    "back": "", "cc": "", "replay": "",
    "note": "\uec4f", "saver": "\ue7f4", "star": "\ue734", "star_on": "\ue735", "later": "\ue823",
    "menu": "\ue700", "view": "\ue890", "tools": "\ue90f", "help": "\ue897", "music": "\ue8d6",
    "enhance": "", "mini": "", "chapters": "", "moon": "",
}

_icon_family: list[str] | None = None

# The type: EG Tessel, the EG apps' own typeface (assets\fonts, or as installed on this PC); Segoe UI where it's missing
UI = "EG Tessel"
UI_FALLBACK = "Segoe UI"
UI_STYLES = ("Light", "Regular", "Medium", "SemiBold", "Bold", "Italic")    # the weights Lyrelight draws with
_ui_family: str | None = None


def ui_family() -> str:
    """EG Tessel once it's loaded (from the fonts folder in assets, a few milliseconds, or installed in Windows), else Segoe UI"""
    global _ui_family
    if _ui_family is None:
        from . import paths
        d = paths.assets_dir() / "fonts"
        for n in UI_STYLES:
            f = d / f"EGTessel-{n}.ttf"
            if f.exists():
                QFontDatabase.addApplicationFont(str(f))
        _ui_family = UI if UI in QFontDatabase.families() else UI_FALLBACK
    return _ui_family


# Windows gives Qt a font of its own, Segoe UI, for some kinds of widget: lists, trees and tables (the music sidebar),
# menus, tooltips, the status bar, message boxes. Qt keeps those apart from the app's font and puts them back each time a
# style sheet is set, so they're given EG Tessel by name, after it. Their sizes stay as Windows has them. The other names
# are kinds Qt can be given a font for on other versions: left alone unless they come with one of their own.
# EG Tessel's line is 2 px shorter than Segoe UI's (14 against 16 at 12 px), so the rows of lists, trees, menus and
# tooltips have 1 px more padding above and below than they had: each is as tall as before.
WINDOWS_FONT_KINDS = ("QAbstractItemView", "QMenu", "QMenuBar", "QTipLabel", "QStatusBar", "QMessageBox", "QDockWidgetTitle",
                      "QMdiSubWindowTitleBar", "QMenuItem", "QListView", "QHeaderView", "QComboMenuItem", "QComboLineEdit",
                      "QLabel", "QPushButton", "QCheckBox", "QRadioButton", "QToolButton")


def keep_fonts(app: QApplication | None = None) -> None:
    """EG Tessel for the kinds of widget Windows gives a font of their own (see WINDOWS_FONT_KINDS)"""
    app = app or QApplication.instance()
    if app is None:
        return
    want = app.font().families()
    for kind in WINDOWS_FONT_KINDS:
        have = QApplication.font(kind)
        if have.families() != want:
            f = QFont(have)
            f.setFamilies(want)
            if ui_family() == UI:
                f.setFeature(QFont.Tag("tnum"), 1)
            app.setFont(f, kind)


def ui_font(size: float = 0, weight=None) -> QFont:
    """The interface's typeface (with Segoe UI behind it for letters it hasn't), its figures all one width so times and counts
    don't shift as they change; size in pixels, or the app's own size if 0"""
    f = QFont(QApplication.font()) if QApplication.instance() is not None else QFont()
    f.setFamilies([ui_family(), UI_FALLBACK])
    if ui_family() == UI:
        f.setFeature(QFont.Tag("tnum"), 1)
    if size:
        f.setPixelSize(max(6, round(size)))
    if weight is not None:
        f.setWeight(weight)
    return f


def icon_families() -> list[str]:
    global _icon_family
    if _icon_family is None:
        fams = set(QFontDatabase.families())
        _icon_family = [f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if f in fams]
    return _icon_family


def icon_font(size: int = 12) -> QFont:
    f = QFont()
    fams = icon_families()
    if fams:
        f.setFamilies(fams)
    f.setPixelSize(size)
    return f


def icon_button(name: str, tooltip: str = "", size: int = 15, checkable: bool = False,
                text_fallback: str = "") -> QToolButton:
    b = QToolButton()
    if icon_families():
        b.setText(ICONS.get(name, "?"))
        b.setFont(icon_font(size))
    else:
        b.setText(text_fallback or name)
    b.setToolTip(tooltip)
    b.setCheckable(checkable)
    b.setAutoRaise(True)
    b.setFocusPolicy(b.focusPolicy().NoFocus)
    b.setProperty("iconbtn", True)
    return b


class _EdgeButton(QToolButton):
    """An arrow to a line: to the very start or end of the video. (The signs with a triangle mean another video.)"""

    def __init__(self, end: bool):
        super().__init__()
        self._end = end

    def paintEvent(self, _e):
        opt = QStyleOptionToolButton()
        self.initStyleOption(opt)
        opt.text = ""  # it's only there for the size
        p = QStylePainter(self)
        p.drawComplexControl(QStyle.CC_ToolButton, opt)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(TEXT), 1.25, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.translate(QPointF(self.rect().center()) + QPointF(0.5, 0.5))
        if not self._end:
            p.scale(-1, 1)
        p.drawLine(QPointF(6.5, -5.5), QPointF(6.5, 5.5))
        p.drawLine(QPointF(-6.5, 0), QPointF(3.5, 0))
        p.drawPolyline([QPointF(-0.2, -3.8), QPointF(3.6, 0), QPointF(-0.2, 3.8)])


def edge_button(end: bool, tooltip: str) -> QToolButton:
    b = _EdgeButton(end)
    b.setText(ICONS["step_fwd"] if icon_families() else ">|")
    b.setFont(icon_font(15))
    b.setToolTip(tooltip)
    b.setAutoRaise(True)
    b.setFocusPolicy(Qt.NoFocus)
    b.setProperty("iconbtn", True)
    return b


def glyph_icon(name: str, size: int = 16) -> QIcon:
    """An icon-font glyph as a QIcon (dim, and bright when selected), for tabs."""
    icon = QIcon()
    if not icon_families():
        return icon
    for mode, color in ((QIcon.Normal, TEXT_DIM), (QIcon.Selected, ACCENT)):
        pm = QPixmap(size * 3, size * 3)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setFont(icon_font(size * 3))
        p.setPen(QColor(color))
        p.drawText(pm.rect(), Qt.AlignCenter, ICONS[name])
        p.end()
        icon.addPixmap(pm, QIcon.Normal, QIcon.On if mode == QIcon.Selected else QIcon.Off)
    return icon


def set_button_icon(b: QToolButton, name: str) -> None:
    if icon_families():
        b.setText(ICONS.get(name, "?"))


def set_look(app: QApplication, look: str | bool, high: bool) -> bool:
    """Dark, Graphite, Midnight or Light (True for Light, False for Dark also do), and high contrast over any (it is black).
    Returns whether anything changed; when it did, the style sheet is set again, styled() widgets are given theirs and
    `notifier.changed` is sent."""
    global HIGH, LIGHT, LOOK
    if isinstance(look, bool):
        look = "light" if look else "dark"
    if look not in _SETS:
        look = "dark"
    if (look, high) == (LOOK, HIGH):
        return False
    LOOK, LIGHT, HIGH = look, look == "light", high
    globals().update(_HIGH if high else _SETS[look])
    apply_theme(app)
    for w, make in list(_styled.items()):
        try:
            w.setStyleSheet(make())
        except RuntimeError:     # its C++ side is gone
            pass
    notifier.changed.emit()
    for w in app.topLevelWidgets():         # title bars and frames as the look: windows already open
        if w.isVisible() and w.testAttribute(Qt.WA_WState_Created):
            frame(w)
    for w in app.allWidgets():
        w.update()
    return True


def set_contrast(app: QApplication, high: bool) -> bool:
    """Returns whether anything changed."""
    return set_look(app, LOOK, high)


def dark() -> bool:
    """Whether the look is a dark one (Dark, Graphite, Midnight, or high contrast)"""
    return HIGH or not LIGHT


def pick(dark_colour, light_colour):
    """One of two colours made for a place: Light's in Light, else Dark's (high contrast sees to itself); in Graphite and
    Midnight, Dark's grey as that look's"""
    if HIGH:
        return dark_colour
    if LIGHT:
        return light_colour
    if LOOK != "dark" and isinstance(dark_colour, str) and dark_colour not in _OWN[LOOK]:     # not the look's own already
        return _shifted(LOOK, dark_colour)
    return dark_colour


# Dark's greys to Graphite's and Midnight's, channel by channel, through the surfaces each has (Dark's value, the look's):
# field, frame, panel, raised, hairline, edge, edge under the pointer, text. Colours that aren't greys or dark (the accent,
# status colours, what's drawn over a picture) stay as they are.
_CURVES = {"graphite": ((0x00, 0x0a), (0x11, 0x1f), (0x15, 0x24), (0x1d, 0x29), (0x24, 0x34), (0x2f, 0x45), (0x4a, 0x5f),
                        (0xd8, 0xe9), (0xff, 0xff)),
           "midnight": ((0x00, 0x00), (0x1d, 0x08), (0x24, 0x17), (0x26, 0x1b), (0x2f, 0x2b), (0x4a, 0x47), (0xd8, 0xd8),
                        (0xff, 0xff))}


@functools.lru_cache(maxsize=512)
def _shifted(look: str, c: str) -> str:
    curve = _CURVES.get(look)
    h = c.lstrip("#")
    if curve is None or not c.startswith("#") or len(h) not in (6, 8):
        return c
    try:
        alpha, rgb = (h[:2], h[2:]) if len(h) == 8 else ("", h)
        ch = [int(rgb[i:i + 2], 16) for i in (0, 2, 4)]
    except ValueError:
        return c
    if max(ch) > 0x60 and max(ch) - min(ch) > 0x14:      # a colour, not a grey or a dark tint
        return c

    mean = sum(ch) / 3
    for (a, x), (b, y) in zip(curve, curve[1:]):
        if mean <= b:
            shift = x + (y - x) * (mean - a) / (b - a) - mean      # all three by as much: a tint stays the tint it was
            break
    else:
        shift = 0
    return "#" + alpha + "".join(f"{max(0, min(255, round(v + shift))):02x}" for v in ch)


def colour(c) -> str:
    """A colour given as a value ("#rrggbb": the same in every look, as over a picture), as one of this module's names
    ("TEXT_DIM"), or as a pair (Dark's, Light's)"""
    if isinstance(c, tuple):
        return pick(*c)
    if c and c[0] != "#" and c in _NORMAL:
        return globals()[c]
    return c


def fixed(c) -> bool:
    """Whether a colour given to colour() is a value: then what it's on stays as it is in every look (a picture)"""
    return isinstance(c, str) and c.startswith("#")


_dark_sheet: str | None = None


def dark_sheet() -> str:
    """Dark's style sheet, for a place that stays dark in Light (over the cover of Now playing, the Stage): its buttons,
    lists and words as in Dark"""
    global _dark_sheet, LIGHT
    if _dark_sheet is None:
        now, was = {k: globals()[k] for k in _NAMES}, LIGHT
        globals().update(_NORMAL)
        LIGHT = False
        try:
            _dark_sheet = _base()
        finally:
            globals().update(now)
            LIGHT = was
    return _dark_sheet


def keep_dark(w) -> None:
    """A place that stays dark in every look (in high contrast it's high contrast's)"""
    styled(w, lambda: dark_sheet() if LIGHT and not HIGH else "")


def on_picture(name: str) -> str:
    """A colour for something over a picture (the video, the Stage): Dark's in Light too, high contrast's in high contrast"""
    return (_HIGH if HIGH else _NORMAL)[name]


# ------------------------------------------------------------------------------------------- the frames Windows draws
def _colorref(color: str) -> int:
    c = QColor(color)
    return c.red() | c.green() << 8 | c.blue() << 16


def _dwm(hwnd: int, attribute: int, value: int) -> None:
    try:
        v = ctypes.c_uint32(value)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), attribute, ctypes.byref(v), 4)
    except (OSError, AttributeError):
        pass


def frame(w) -> None:
    """As a window opens: its title bar dark, in the frame's colour; pop-ups and tooltips with Windows 11's round corners."""
    if sys.platform != "win32" or w.testAttribute(Qt.WA_TranslucentBackground):
        return
    kind = w.windowType()
    if kind in (Qt.Popup, Qt.ToolTip):
        hwnd = int(w.winId())
        _dwm(hwnd, 33, 3 if kind == Qt.ToolTip else 2)       # corners: round small, round
        _dwm(hwnd, 34, _colorref(BORDER_HOVER if HIGH else BORDER))
    elif kind in (Qt.Window, Qt.Dialog, Qt.Tool):
        hwnd = int(w.winId())
        _dwm(hwnd, 20, 1 if dark() else 0)                   # a dark or light title bar (and frame, also without the bar)
        if not w.windowFlags() & Qt.FramelessWindowHint:
            _dwm(hwnd, 35, _colorref(BG))                     # in the frame's own colour
        handle = w.windowHandle()
        if handle is not None:                                # Qt installs a filter only once
            r = w.findChild(_Reframe, options=Qt.FindDirectChildrenOnly)
            handle.installEventFilter(r if r is not None else _Reframe(w))


_AGAIN = (QEvent.ApplicationPaletteChange, QEvent.PaletteChange, QEvent.ThemeChange)


class _Reframe(QObject):
    """Qt makes a frameless window's frame light again after a change of palette or of Windows' colours (its own rule for
    dark frames leaves frameless windows out): just after, the look's own again. The main window with its own top row."""

    def __init__(self, w):
        super().__init__(w)
        self.w = w

    def eventFilter(self, o, e):
        if e.type() in _AGAIN and o.flags() & Qt.FramelessWindowHint:
            QTimer.singleShot(0, self._again)
        return False

    def _again(self):
        try:
            if self.w.testAttribute(Qt.WA_WState_Created):
                frame(self.w)
        except RuntimeError:     # its C++ side is gone
            pass


class RowTree(QTreeWidget):
    """A tree whose chosen or hovered row is one rounded shape from edge to edge, as in File Explorer. The style sheet alone
    would round the branch and each column apart: three pieces."""

    def drawRow(self, p, opt, index):
        if index.flags() & Qt.ItemIsEnabled:          # headings are neither chosen nor lit
            sel = self.selectionModel()
            chosen = sel is not None and sel.isSelected(index)
            hover = False
            if self.viewport().underMouse():
                at = self.indexAt(self.viewport().mapFromGlobal(QCursor.pos()))
                hover = at.isValid() and at.row() == index.row() and at.parent() == index.parent()
            if chosen or hover:
                v = self.visualRect(index)
                r = QRectF(2, v.top() + 1, self.viewport().width() - 4, v.height() - 2)
                p.save()
                p.setRenderHint(QPainter.Antialiasing)
                if HIGH and chosen:
                    p.setPen(QPen(QColor(ACCENT), 2))
                    p.setBrush(Qt.NoBrush)
                    r.adjust(1, 1, -1, -1)
                else:
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(SOFT if chosen else PANEL_2))
                p.drawRoundedRect(r, 5, 5)
                p.restore()
        super().drawRow(p, opt, index)


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    c = QColor
    pal.setColor(QPalette.Window, c(BG))
    pal.setColor(QPalette.WindowText, c(TEXT))
    pal.setColor(QPalette.Base, c(FIELD))
    pal.setColor(QPalette.AlternateBase, c(PANEL))
    pal.setColor(QPalette.ToolTipBase, c(PANEL_2))
    pal.setColor(QPalette.ToolTipText, c(TEXT))
    pal.setColor(QPalette.Text, c(TEXT))
    pal.setColor(QPalette.Button, c(PANEL_2))
    pal.setColor(QPalette.ButtonText, c(TEXT))
    pal.setColor(QPalette.BrightText, c("#ffffff"))
    pal.setColor(QPalette.Highlight, c(ACCENT))
    pal.setColor(QPalette.HighlightedText, c(ON_ACCENT))
    pal.setColor(QPalette.Link, c(ACCENT_2))
    pal.setColor(QPalette.PlaceholderText, c(TEXT_DIM))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, c(DISABLED))
    app.setPalette(pal)
    f = app.font()
    f.setFamilies([ui_family(), UI_FALLBACK])
    if ui_family() == UI:
        f.setFeature(QFont.Tag("tnum"), 1)       # figures one width, as Segoe UI's are
    f.setPointSizeF(9.0)
    app.setFont(f)
    app.setStyleSheet(stylesheet())
    keep_fonts(app)                              # after the style sheet, which brings Windows' own fonts back
    for w in app.topLevelWidgets():
        if w.isVisible():
            frame(w)


def stylesheet() -> str:
    return _base() + (_high() if HIGH else "")


_SHAPES = {"check": ((15, 33), (27, 45), (50, 20)), "up": ((20, 38), (32, 26), (44, 38)), "down": ((20, 26), (32, 38), (44, 26))}


def _mark(name: str, color: str) -> str:
    """A small drawing for the style sheet (a check box's tick, a number box's arrows), as a file it can name; drawn large, so
    it's sharp at any size."""
    from . import paths
    path = paths.cache_dir() / "ui" / f"{name}-{color.lstrip('#')}.png"
    if not path.exists():
        pm = QPixmap(64, 64)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(color), 7.5 if name == "check" else 6.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline([QPointF(x, y) for x, y in _SHAPES[name]])
        p.end()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            pm.save(str(path), "PNG")
        except OSError:
            return ""
    return path.as_posix()


def _base() -> str:
    def over(r, g, bl, a):
        """a panel over the video: dark and see-through; in Light a light one"""
        return f"rgba({r}, {g}, {bl}, {a})" if not LIGHT else f"rgba(246, 246, 248, {min(250, a + 6)})"
    return f"""
QMainWindow, QDialog {{ background: {BG}; }}
QWidget {{ color: {TEXT}; }}
QWidget:disabled {{ color: {DISABLED}; }}
QToolTip {{ background: {PANEL_2}; color: {TEXT}; border: none; padding: 6px 8px; }}
QMenuBar {{ background: {BG}; border-bottom: 1px solid {LINE}; }}
QMenuBar::item {{ padding: 5px 10px; background: transparent; border-radius: 5px; }}
QMenuBar::item:selected {{ background: {HOVER}; }}
QMenu {{ background: {PANEL_2}; border: none; padding: 5px; }}
QMenu::item {{ padding: 7px 28px 7px 26px; border-radius: 5px; margin: 0 1px; }}
QMenu::item:selected {{ background: {SOFT}; color: {TEXT}; }}
QMenu::item:disabled {{ color: {DISABLED}; }}
QMenu::separator {{ height: 1px; background: {TRACK}; margin: 5px 6px; }}
QToolButton {{ border: 2px solid transparent; border-radius: 6px; padding: 2px 4px; background: transparent; }}
QToolButton:focus {{ border-color: {TEXT if not HIGH else ACCENT}; }}
QToolButton:hover {{ background: {HOVER}; }}
QToolButton:pressed {{ background: {PRESSED}; }}
QToolButton:checked {{ background: {SOFT}; color: {ACCENT_TEXT}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}
QPushButton {{ background: {PANEL_2}; border: 1px solid {BORDER}; border-radius: 6px; padding: 5px 14px; }}
QPushButton:hover {{ border-color: {BORDER_HOVER}; }}
QPushButton:pressed {{ background: {PRESSED}; }}
QPushButton:focus {{ border: 2px solid {FOCUS}; padding: 4px 13px; }}
QCheckBox:focus, QRadioButton:focus {{ color: {KNOB_HOVER if not LIGHT else TEXT}; text-decoration: underline; }}
QPushButton:default, QPushButton[accent="true"] {{ background: {ACCENT}; color: {ON_ACCENT}; border: 1px solid {ACCENT}; }}
QPushButton[accent="true"] {{ font-weight: 600; }}
QPushButton:default:focus, QPushButton[accent="true"]:focus {{ border: 2px solid {"#ffffff" if not LIGHT else TEXT}; }}
QPushButton:disabled {{ color: {DISABLED}; }}
QPushButton:default:disabled, QPushButton[accent="true"]:disabled {{ background: {PANEL_2}; color: {DISABLED}; border-color: {BORDER}; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit {{
    background: {FIELD}; border: 1px solid {BORDER}; border-radius: 6px; padding: 3px 7px;
    selection-background-color: {ACCENT}; selection-color: {ON_ACCENT};
}}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover, QPlainTextEdit:hover {{ border-color: {BORDER_HOVER}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{ border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{ background: {PANEL_2}; border: none; padding: 4px; outline: none;
    selection-background-color: {SOFT}; selection-color: {TEXT}; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-origin: border; subcontrol-position: top right; width: 18px;
    border: none; background: transparent; margin: 1px 1px 0 0; border-top-right-radius: 5px; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-origin: border; subcontrol-position: bottom right; width: 18px;
    border: none; background: transparent; margin: 0 1px 1px 0; border-bottom-right-radius: 5px; }}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
    background: {HOVER}; }}
QSpinBox::up-button:pressed, QDoubleSpinBox::up-button:pressed, QSpinBox::down-button:pressed, QDoubleSpinBox::down-button:pressed {{
    background: {PRESSED}; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url("{_mark("up", TEXT_DIM)}"); width: 10px; height: 10px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url("{_mark("down", TEXT_DIM)}"); width: 10px; height: 10px; }}
QSpinBox::up-arrow:hover, QDoubleSpinBox::up-arrow:hover {{ image: url("{_mark("up", TEXT)}"); }}
QSpinBox::down-arrow:hover, QDoubleSpinBox::down-arrow:hover {{ image: url("{_mark("down", TEXT)}"); }}
QSpinBox::up-arrow:disabled, QSpinBox::up-arrow:off, QDoubleSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:off {{
    image: url("{_mark("up", DISABLED)}"); }}
QSpinBox::down-arrow:disabled, QSpinBox::down-arrow:off, QDoubleSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:off {{
    image: url("{_mark("down", DISABLED)}"); }}
QSlider::groove:horizontal {{ height: 4px; background: {TRACK}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {KNOB}; width: 12px; height: 12px; margin: -4px 0; border-radius: 6px; }}
QSlider::handle:horizontal:hover {{ background: {KNOB_HOVER}; }}
QSlider::groove:vertical {{ width: 4px; background: {TRACK}; border-radius: 2px; }}
QSlider::add-page:vertical {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:vertical {{ background: {KNOB}; width: 14px; height: 14px; margin: 0 -5px; border-radius: 7px; }}
QSlider::handle:vertical:hover {{ background: {KNOB_HOVER}; }}
QSlider::handle:vertical:focus {{ background: {KNOB_HOVER if not LIGHT else FIELD}; border: 2px solid {ACCENT}; }}
QSlider::handle:horizontal:focus {{ background: {KNOB_HOVER if not LIGHT else FIELD}; border: 2px solid {ACCENT}; width: 14px; height: 14px; margin: -7px 0; border-radius: 9px; }}
{_light_knobs() if LIGHT else ""}QGroupBox {{ border: 1px solid {BORDER}; border-radius: 6px; margin-top: 14px; padding: 8px 6px 6px 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {TEXT_DIM}; }}
QSplitter::handle {{ background: {BG}; }}
QSplitter::handle:horizontal {{ width: 4px; }}
QSplitter::handle:vertical {{ height: 4px; }}
QSplitter::handle:hover {{ background: {ACCENT}; }}
QScrollBar:horizontal {{ height: 12px; background: transparent; }}
QScrollBar:vertical {{ width: 12px; background: transparent; }}
QScrollBar::handle {{ background: {SCROLL}; border-radius: 3px; margin: 3px; min-width: 28px; min-height: 28px; }}
QScrollBar::handle:hover, QScrollBar::handle:pressed {{ background: {SCROLL_HOVER}; border-radius: 4px; margin: 2px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QListWidget {{ background: {FIELD}; border: none; outline: none; }}
QListWidget::item {{ border-radius: 5px; padding: 5px 4px; color: {TEXT}; }}
QListWidget::item:hover {{ background: {HOVER}; }}
QListWidget::item:selected {{ background: {SOFT}; color: {TEXT}; }}
QProgressBar {{ background: {FIELD}; border: 1px solid {BORDER}; border-radius: 6px; text-align: center; height: 18px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 5px; }}
QStatusBar {{ background: {BG}; color: {TEXT_DIM}; border-top: 1px solid {LINE}; }}
QStatusBar::item {{ border: none; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border: 1px solid {BOX_EDGE}; border-radius: 4px; background: {FIELD}; }}
QCheckBox::indicator:hover {{ border-color: {ACCENT}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url("{_mark("check", ON_ACCENT)}"); }}
QCheckBox::indicator:disabled {{ border-color: {DISABLED}; }}
QCheckBox::indicator:checked:disabled {{ background: {DISABLED}; }}
QRadioButton {{ spacing: 8px; }}
QRadioButton::indicator {{ width: 12px; height: 12px; border: 1px solid {RING_EDGE}; border-radius: 7px; background: {FIELD}; }}
QRadioButton::indicator:hover {{ border-color: {ACCENT}; }}
QRadioButton::indicator:checked {{ border: 4px solid {ACCENT}; width: 6px; height: 6px; background: {ON_ACCENT}; }}
QLabel[panelTitle="true"] {{ color: {TEXT_DIM}; font-weight: 600; letter-spacing: 1px; padding: 6px 8px; }}
QFrame[panel="true"] {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 6px; }}
QLabel[timecode="true"] {{ font-family: Consolas, 'Cascadia Mono', monospace; font-size: 13px; color: {BRIGHT}; }}
QLabel[dim="true"] {{ color: {TEXT_DIM}; }}
QTabBar#pageTabs {{ background: {BG}; border-bottom: 1px solid {LINE}; }}
QTabBar#pageTabs::tab {{ background: transparent; color: {TEXT_DIM}; padding: 7px 16px 6px 12px; border: none;
    border-bottom: 2px solid transparent; font-weight: 600; margin: 4px 1px 0 1px; border-top-left-radius: 6px;
    border-top-right-radius: 6px; }}
QTabBar#pageTabs::tab:first {{ margin-left: 46px; }}
QLabel#appName {{ color: {TEXT}; font-size: 14px; font-weight: 600; background: transparent; }}
QTabBar#pageTabs::tab:hover {{ color: {TEXT}; background: {PANEL if not LIGHT else HOVER}; }}
QTabBar#pageTabs::tab:selected {{ color: {TEXT}; }}
QWidget#browserSide {{ background: {PANEL}; border-right: 1px solid {LINE}; }}
QTreeWidget#browserTree {{ background: transparent; border: none; outline: none; show-decoration-selected: 0; }}
QTreeWidget#eqTree {{ background: {FIELD}; border: 1px solid {BORDER}; border-radius: 6px; outline: none; show-decoration-selected: 0; }}
QTreeWidget#browserTree::item, QTreeWidget#eqTree::item {{ padding: 5px 2px; }}
QTreeWidget#browserTree::item, QTreeWidget#browserTree::item:hover, QTreeWidget#browserTree::item:selected {{
    background: transparent; border: none; }}
QTreeWidget#browserTree::item:selected {{ color: {ACCENT_TEXT}; }}
QTreeWidget#eqTree::item:hover {{ background: {HOVER}; }}
QTreeWidget#eqTree::item:selected {{ background: {SOFT}; color: {ACCENT_TEXT}; }}
QListView#browserGrid {{ background: {BG}; border: none; outline: none; }}
QLabel#browserTitle {{ font-size: 17px; font-weight: 600; }}
QLabel#welcomeTitle {{ font-size: 24px; font-weight: 600; padding-top: 10px; }}
QPushButton#welcomeButton {{ padding: 10px 26px; font-size: 14px; }}
QFrame#upNext {{ background: {over(18, 18, 20, 235)}; border: 1px solid {"#3a3a40" if not LIGHT else BORDER}; border-radius: 8px; }}
QFrame#upNext QLabel {{ background: transparent; }}
QLabel#upNextName {{ font-size: 14px; font-weight: 600; }}
QFrame#queuePanel {{ background: {over(14, 14, 16, 242)}; border-left: 1px solid {"#2b2b30" if not LIGHT else BORDER}; }}
QFrame#queuePanel QLabel {{ background: transparent; }}
QLabel#queueTitle {{ font-size: 16px; font-weight: 600; background: transparent; }}
QFrame#enhancePanel {{ background: {over(14, 14, 16, 246)}; border-left: 1px solid {"#2b2b30" if not LIGHT else BORDER}; }}
QFrame#enhancePanel QLabel, QScrollArea#enhanceArea, QScrollArea#enhanceArea > QWidget > QWidget {{ background: transparent; }}
QLabel#enhanceTitle {{ font-weight: 600; font-size: 13px; }}
QPushButton#segment {{ padding: 5px 4px; background: {PANEL}; border: 1px solid {BORDER}; }}
QPushButton#segment:focus {{ border: 2px solid {FOCUS}; padding: 4px 3px; }}
QPushButton#segment:hover {{ border-color: {BORDER_HOVER}; }}
QPushButton#segment:checked {{ background: {SOFT}; color: {ACCENT_TEXT}; border-color: {ACCENT}; }}
QPushButton#segment:checked:focus {{ border-color: {FOCUS}; }}
QPushButton#segment:checked:disabled {{ background: {PANEL_2}; color: {TEXT_DIM}; border-color: {BORDER_HOVER}; }}
QPushButton#skipButton {{ background: rgba(20, 20, 22, 225); color: #ffffff; border: 1px solid rgba(255, 255, 255, 130);
    border-radius: 5px; padding: 10px 24px; font-size: 14px; font-weight: 600; }}
QPushButton#skipButton:hover {{ background: #ffffff; color: #111111; }}
QListWidget#queueList, QListWidget#tracksList {{ background: transparent; }}
QListWidget#queueList::item, QListWidget#queueList::item:selected, QListWidget#queueList::item:hover {{ background: transparent; border: none; padding: 0; }}
QFrame#tracksPanel {{ background: {over(16, 16, 18, 240)}; border: 1px solid {"#3a3a40" if not LIGHT else BORDER}; border-radius: 10px; }}
QListWidget#tracksList::item {{ padding: 7px 8px; font-size: 13px; }}
QListWidget#tracksList::item:selected {{ background: transparent; border: none; color: {TEXT}; }}
QPushButton#movieToggle:checked {{ background: {SOFT}; color: {ACCENT_TEXT}; border-color: {ACCENT}; }}
QToolButton#captionBadge {{ color: {ACCENT_TEXT}; padding: 1px 6px; }}
QPushButton#linkButton {{ background: transparent; border: none; color: {ACCENT_2}; padding: 4px; }}
QPushButton#linkButton:hover {{ color: {"#7ab0ff" if not LIGHT else "#0f4fa8"}; }}
QPushButton#linkButton:focus {{ border: 2px solid {FOCUS}; padding: 2px; }}
QListWidget#accessPages {{ background: {PANEL}; border: none; font-size: 13px; padding: 2px 0; }}
QListWidget#accessPages::item {{ padding: 9px 12px 8px 12px; margin: 1px 6px 1px 4px; border-radius: 6px; }}
QListWidget#accessPages::item:selected {{ background: {SOFT}; color: {TEXT}; }}
QWidget#settingsSide {{ background: {PANEL}; border-right: 1px solid {LINE}; }}
QScrollArea#accessArea, QScrollArea#accessArea > QWidget > QWidget {{ background: transparent; }}
"""


def _light_knobs() -> str:
    """Light's slider handles: white with an edge, as Windows draws them, so they stand apart from the accent beside them"""
    return f"""
QSlider::handle:horizontal {{ width: 10px; height: 10px; margin: -4px 0; border: 1px solid {BORDER_HOVER}; border-radius: 6px; }}
QSlider::handle:vertical {{ width: 12px; height: 12px; margin: 0 -5px; border: 1px solid {BORDER_HOVER}; border-radius: 7px; }}
QSlider::handle:horizontal:hover, QSlider::handle:vertical:hover {{ border-color: {ACCENT}; }}
QSlider::handle:horizontal:focus {{ width: 10px; height: 10px; margin: -5px 0; border: 2px solid {ACCENT}; border-radius: 7px; }}
QSlider::handle:vertical:focus {{ width: 10px; height: 10px; margin: 0 -5px; border: 2px solid {ACCENT}; border-radius: 7px; }}
"""


def _high() -> str:
    """Laid over the normal look: black, white and yellow, with borders around everything."""
    return f"""
QPushButton, QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit {{ background: #000000; color: #ffffff; border: 2px solid #ffffff; }}
QPushButton {{ padding: 4px 13px; }}
QPushButton:hover {{ border-color: {ACCENT}; color: {ACCENT}; }}
QPushButton:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border: 3px solid {ACCENT}; }}
QPushButton:focus {{ padding: 3px 12px; }}
QPushButton:default, QPushButton[accent="true"] {{ background: {ACCENT}; color: #000000; border: 2px solid {ACCENT}; }}
QPushButton:default:focus, QPushButton[accent="true"]:focus {{ border: 3px solid #ffffff; }}
QPushButton:disabled {{ color: #a0a0a0; border-color: #a0a0a0; }}
QPushButton:default:disabled, QPushButton[accent="true"]:disabled {{ background: #000000; color: #a0a0a0; border: 2px solid #a0a0a0; }}
QPushButton#segment {{ background: #000000; border: 2px solid #ffffff; padding: 4px 3px; }}
QPushButton#segment:checked, QPushButton#movieToggle:checked {{ background: {ACCENT}; color: #000000; border: 2px solid {ACCENT}; font-weight: 700; }}
QPushButton#segment:focus, QPushButton#segment:checked:focus {{ border: 3px solid #6ec6ff; padding: 3px 2px; }}
QPushButton#segment:checked:disabled {{ background: #000000; color: #a0a0a0; border: 2px solid #a0a0a0; }}
QPushButton#linkButton {{ text-decoration: underline; border: none; }}
QToolButton:hover {{ background: #000000; border: 2px solid #ffffff; }}
QToolButton:focus {{ border: 2px solid {ACCENT}; }}
QToolButton:checked {{ background: {ACCENT}; color: #000000; }}
QMenu, QToolTip {{ background: #000000; border: 2px solid #ffffff; color: #ffffff; }}
QMenu::item:selected {{ background: {ACCENT}; color: #000000; }}
QComboBox QAbstractItemView {{ selection-background-color: {ACCENT}; selection-color: #000000; }}
QListWidget#accessPages::item:selected {{ background: #000000; color: {ACCENT}; border: 2px solid {ACCENT}; }}
QScrollBar::handle:hover, QScrollBar::handle:pressed {{ background: {ACCENT}; }}
QMenu::item:disabled {{ color: #a0a0a0; }}
QSlider::groove:horizontal {{ background: #808080; height: 6px; }}
QSlider::handle:horizontal {{ background: #ffffff; width: 16px; height: 16px; margin: -5px 0; border-radius: 8px; }}
QCheckBox::indicator, QRadioButton::indicator {{ border: 2px solid #ffffff; background: #000000; width: 16px; height: 16px; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border: 2px solid {ACCENT}; }}
QScrollBar::handle {{ background: #ffffff; }}
QListWidget, QTreeWidget#browserTree, QTreeWidget#eqTree {{ background: #000000; }}
QListWidget::item:selected, QTreeWidget#eqTree::item:selected {{ background: #000000; color: {ACCENT}; border: 2px solid {ACCENT}; }}
QTreeWidget#browserTree::item:selected {{ background: transparent; color: {ACCENT}; border: none; }}
QTabBar#pageTabs::tab:selected {{ color: {ACCENT}; }}
QGroupBox, QFrame[panel="true"] {{ border: 2px solid #ffffff; }}
QFrame#upNext, QFrame#tracksPanel {{ background: #000000; border: 2px solid #ffffff; }}
QFrame#queuePanel, QFrame#enhancePanel {{ background: #000000; border-left: 2px solid #ffffff; }}
QPushButton#skipButton {{ background: #000000; border: 2px solid #ffffff; }}
QLabel[dim="true"], QStatusBar, QLabel[panelTitle="true"] {{ color: #f0f0f0; }}
"""
