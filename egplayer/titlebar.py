"""Lyrelight's own top row in place of Windows' title bar.

The window stays a Windows window with a frame in every way but the drawing: Windows still resizes it at its edges, moves
and snaps it by the row, shows Snap Layouts on the maximize button, animates minimizing and maximizing, and draws its
shadow and round corners. Only the title bar has gone: the top row (the name, ☰, the pages and, at its right end, the
minimize, maximize and close buttons) takes its place. Settings → General brings Windows' title bar back.

How: Qt is told the window has no frame, so Qt's sizes are the window's own; then Windows' caption and sizing styles are
put back, and these messages are answered here:
- WM_NCCALCSIZE: all of the window is Lyrelight's to draw;
- WM_NCHITTEST: the edges resize it, the empty parts of the row move it, and the maximize button is Windows' own kind of
  button (Snap Layouts appear only for that);
- the maximize button's mouse messages, which Windows sends as a title-bar button's, not as Qt's;
- a right-click on the row: Windows' window menu, as on a title bar (Qt would take it as a click inside the window);
- Alt+Space: the same menu, below the name (Qt would open it over the name, at the window's corner).
Maximized, Windows insists on letting the frame hang 8 px past the monitor's edges (it shows only on that monitor): the
window's content is kept inside by as much, so the row starts at the screen's top edge.
Full screen and the mini player change the window's styles themselves: `refresh()` puts the right ones back after them.
"""
from __future__ import annotations

import ctypes
import math
import sys
from ctypes import wintypes

from PySide6.QtCore import QEvent, QMargins, QObject, QPoint, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QPainter, QPainterPath
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QAbstractButton, QWidget
from shiboken6 import isValid

from . import theme

KEY = "window/windows_title_bar"        # True: Windows' title bar above the row, as before 2.4

WIDTH = 46                              # each window button, as Windows 11 has them
FLOAT_HEIGHT = 32                       # the buttons by themselves, when the row is hidden in a window
FLOAT_BAND = 32                         # then: the top of a picture moves the window (where it has no button)
FLOAT_NEAR = 96                         # the buttons show while the pointer is this near the top
SIDE, TOP, CORNER = 5, 4, 14            # resizing: the edges inside the window, and how far a corner reaches along them

# ---------------------------------------------------------------------------------------------------------------- Windows
WM_NCCALCSIZE, WM_NCHITTEST = 0x0083, 0x0084
WM_NCMOUSEMOVE, WM_NCLBUTTONDOWN, WM_NCLBUTTONUP, WM_NCLBUTTONDBLCLK = 0x00A0, 0x00A1, 0x00A2, 0x00A3
WM_NCRBUTTONUP, WM_SYSKEYDOWN, VK_SPACE = 0x00A5, 0x0104, 0x20
WM_NCMOUSELEAVE, WM_SYSCOMMAND = 0x02A2, 0x0112
HTCLIENT, HTCAPTION, HTMAXBUTTON = 1, 2, 9
HTLEFT, HTRIGHT, HTTOP, HTTOPLEFT, HTTOPRIGHT, HTBOTTOM, HTBOTTOMLEFT, HTBOTTOMRIGHT = 10, 11, 12, 13, 14, 15, 16, 17
SC_SIZE, SC_MOVE, SC_MINIMIZE, SC_MAXIMIZE, SC_CLOSE, SC_RESTORE = 0xF000, 0xF010, 0xF020, 0xF030, 0xF060, 0xF120
GWL_STYLE = -16
WS_CAPTION, WS_THICKFRAME, WS_SYSMENU, WS_MINIMIZEBOX, WS_MAXIMIZEBOX = 0x00C00000, 0x00040000, 0x00080000, 0x00020000, 0x00010000
FRAME_STYLES = WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_FRAMECHANGED, SWP_NOOWNERZORDER = 0x1, 0x2, 0x4, 0x10, 0x20, 0x200
TME_LEAVE, TME_NONCLIENT = 0x2, 0x10
MF_ENABLED, MF_GRAYED = 0x0, 0x1
TPM_RIGHTBUTTON, TPM_RETURNCMD = 0x0002, 0x0100
ABM_GETSTATE, ABM_GETAUTOHIDEBAREX, ABS_AUTOHIDE = 0x4, 0xB, 0x1
LONG_PTR = ctypes.c_ssize_t


class MARGINS(ctypes.Structure):
    _fields_ = [("left", ctypes.c_int), ("right", ctypes.c_int), ("top", ctypes.c_int), ("bottom", ctypes.c_int)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]


class TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("flags", wintypes.DWORD), ("hwnd", wintypes.HWND), ("hover", wintypes.DWORD)]


class APPBARDATA(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("hwnd", wintypes.HWND), ("message", wintypes.UINT), ("edge", wintypes.UINT),
                ("rc", wintypes.RECT), ("lparam", wintypes.LPARAM)]


if sys.platform == "win32":
    # their own handles on the DLLs: argtypes set here don't change what other modules' ctypes.windll calls expect
    _u = ctypes.WinDLL("user32")
    _dwm = ctypes.WinDLL("dwmapi")
    _shell = ctypes.WinDLL("shell32")
    _u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    _u.GetWindowLongPtrW.restype = LONG_PTR
    _u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, LONG_PTR]
    _u.SetWindowLongPtrW.restype = LONG_PTR
    _u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
    _u.IsZoomed.argtypes = [wintypes.HWND]
    _u.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    _u.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    _u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _u.MonitorFromRect.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD]
    _u.MonitorFromRect.restype = wintypes.HANDLE
    _u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
    _u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _u.TrackMouseEvent.argtypes = [ctypes.POINTER(TRACKMOUSEEVENT)]
    _u.GetSystemMenu.argtypes = [wintypes.HWND, wintypes.BOOL]
    _u.GetSystemMenu.restype = wintypes.HANDLE
    _u.EnableMenuItem.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.UINT]
    _u.SetMenuDefaultItem.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.UINT]
    _u.TrackPopupMenuEx.argtypes = [wintypes.HANDLE, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.HWND, ctypes.c_void_p]
    _u.TrackPopupMenuEx.restype = wintypes.BOOL
    _dwm.DwmExtendFrameIntoClientArea.argtypes = [wintypes.HWND, ctypes.POINTER(MARGINS)]
    _dwm.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    _shell.SHAppBarMessage.argtypes = [wintypes.DWORD, ctypes.POINTER(APPBARDATA)]
    _shell.SHAppBarMessage.restype = ctypes.c_size_t


def edge(x: float, y: float, w: int, h: int, side: int = SIDE, top: int = TOP, corner: int = CORNER) -> int:
    """Which edge or corner of a window w × h a point is on, for resizing: Windows' code for it, or 0 for none"""
    if y < top:
        return HTTOPLEFT if x < corner else HTTOPRIGHT if x >= w - corner else HTTOP
    if y >= h - side:
        return HTBOTTOMLEFT if x < corner else HTBOTTOMRIGHT if x >= w - corner else HTBOTTOM
    if x < side:
        return HTTOPLEFT if y < corner else HTBOTTOMLEFT if y >= h - corner else HTLEFT
    if x >= w - side:
        return HTTOPRIGHT if y < corner else HTBOTTOMRIGHT if y >= h - corner else HTRIGHT
    return 0


def _words(lparam: int) -> tuple[int, int]:
    """A point in a message: two signed 16-bit numbers (a monitor left of or above the main one has negative ones)"""
    return ctypes.c_short(lparam & 0xFFFF).value, ctypes.c_short((lparam >> 16) & 0xFFFF).value


def _autohide_edges(monitor: wintypes.RECT) -> set[int]:
    """The sides of this monitor with a taskbar that hides itself: a maximized window leaves it a sliver to come back by"""
    abd = APPBARDATA(size=ctypes.sizeof(APPBARDATA))
    if not _shell.SHAppBarMessage(ABM_GETSTATE, ctypes.byref(abd)) & ABS_AUTOHIDE:
        return set()
    found = set()
    for side in range(4):                               # left, top, right, bottom
        abd = APPBARDATA(size=ctypes.sizeof(APPBARDATA), edge=side, rc=monitor)
        if _shell.SHAppBarMessage(ABM_GETAUTOHIDEBAREX, ctypes.byref(abd)):
            found.add(side)
    return found


def work_area(rect: wintypes.RECT) -> wintypes.RECT:
    """Where a window in this rectangle shows when maximized: its monitor's work area, less 2 px by a hiding taskbar"""
    info = MONITORINFO(size=ctypes.sizeof(MONITORINFO))
    _u.GetMonitorInfoW(_u.MonitorFromRect(ctypes.byref(rect), 2), ctypes.byref(info))   # 2: the nearest monitor
    r = info.work
    out = wintypes.RECT(r.left, r.top, r.right, r.bottom)
    for side in _autohide_edges(info.monitor):
        if side == 0:
            out.left += 2
        elif side == 1:
            out.top += 2
        elif side == 2:
            out.right -= 2
        else:
            out.bottom -= 2
    return out


# ---------------------------------------------------------------------------------------------------------------- buttons
class CaptionButton(QAbstractButton):
    """Minimize, maximize or close, drawn as Windows 11 draws them, in Lyrelight's colours."""

    GLYPHS = {"min": "", "max": "", "restore": "", "close": ""}
    NAMES = {"min": "Minimize", "max": "Maximize", "restore": "Restore Down", "close": "Close"}

    def __init__(self, kind: str, parent: QWidget):
        super().__init__(parent)
        self.kind = self.shown = kind
        self.hot = self.down = False        # the maximize button's pointer, from Windows (Qt doesn't see it there)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_Hover)
        self._name()

    def _name(self):
        name = self.NAMES[self.shown]
        self.setAccessibleName(name)
        if self.kind != "max":              # there Windows shows its Snap Layouts instead
            self.setToolTip(name)

    def show_as(self, kind: str):
        if kind != self.shown:
            self.shown = kind
            self._name()
            self.update()

    def set_pointer(self, hot: bool, down: bool):
        if (hot, down) != (self.hot, self.down):
            self.hot, self.down = hot, down
            self.update()

    def sizeHint(self):
        return QSize(WIDTH, FLOAT_HEIGHT)

    def paintEvent(self, e):
        p = QPainter(self)
        lit = self.hot or self.underMouse()
        down = self.down or self.isDown()
        # by themselves they're over the video: Dark's colours in every look
        c = theme.on_picture if getattr(self.parentWidget(), "floating", False) else lambda name: getattr(theme, name)
        glyph = QColor(c("TEXT") if self.window().isActiveWindow() else c("TEXT_DIM"))
        back = None
        if self.kind == "close" and (lit or down):
            back, glyph = QColor(176, 39, 25) if down else QColor(196, 43, 28), QColor("#ffffff")     # Windows' own red
        elif lit or down:
            if theme.HIGH:
                back, glyph = QColor(theme.ACCENT), QColor(theme.ON_ACCENT)
            else:
                back = QColor(c("PRESSED") if down else c("HOVER"))
        if back is not None:
            p.fillRect(self.rect(), back)
        p.setFont(theme.icon_font(10))
        p.setPen(glyph)
        p.drawText(self.rect(), int(Qt.AlignCenter), self.GLYPHS[self.shown])


class CaptionButtons(QWidget):
    """The three window buttons, at the window's top right: at the end of the row, or by themselves when the row is hidden."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("captionButtons")
        self.floating = False
        self.min, self.max, self.close = (CaptionButton(k, self) for k in ("min", "max", "close"))
        self.set_height(FLOAT_HEIGHT)

    def set_height(self, h: int):
        for i, b in enumerate((self.min, self.max, self.close)):
            b.setGeometry(i * WIDTH, 0, WIDTH, h)
        self.resize(3 * WIDTH, h)

    def paintEvent(self, e):
        if not self.floating:               # in the row: the row shows through
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QColor(theme.on_picture("BG"))        # over the video: dark in every look
        c.setAlpha(255 if theme.HIGH else 225)
        r = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(r.adjusted(0, -10, 10, 0), 8, 8)      # only the bottom left corner rounds
        p.fillPath(path, c)


# ---------------------------------------------------------------------------------------------------------------- the frame
class Chrome(QObject):
    """Windows' title bar away, Lyrelight's top row in its place (see the module's note).

    window: the main window; its nativeEvent hands messages to native(). tabs: the top row, with drag_at(point) and
    set_room(width, name). state(): "window", "full" (full screen of either kind) or "mini".
    menu_opens(): as Alt+Space opens Windows' window menu (the window's own use of Alt lets it be)."""

    def __init__(self, window, tabs, qs, state, menu_opens=None):
        super().__init__(window)
        self.w, self.tabs, self.qs, self.state = window, tabs, qs, state
        self.menu_opens = menu_opens        # called as Alt+Space opens the window menu: the Alt key is spoken for
        self.on = sys.platform == "win32" and not qs.value(KEY, False, type=bool)
        self.framed = False                 # Windows' frame styles are on the window, its title bar Lyrelight's row
        self._hwnd = 0
        self._inset = QMargins()           # maximized: the content kept inside the monitor
        self.buttons = CaptionButtons(window)
        self.buttons.hide()
        self.buttons.min.clicked.connect(window.showMinimized)
        self.buttons.max.clicked.connect(self.toggle_max)
        self.buttons.close.clicked.connect(window.close)
        self._fade = QTimer(self, singleShot=True, interval=1800, timeout=self._float_away)
        self._relayout = QTimer(self, singleShot=True, interval=0, timeout=self._lay_out)
        tabs.installEventFilter(self)
        window.installEventFilter(self)

    # ---- the switch in Settings
    def set_windows_title_bar(self, on: bool):
        self.qs.setValue(KEY, bool(on))
        self.on = sys.platform == "win32" and not on
        self.refresh()

    # ---- styles: after a change of state (full screen, mini player, the switch) and once at the start
    def refresh(self):
        if sys.platform != "win32":
            return
        w = self.w
        hwnd = self._hwnd = int(w.winId())
        handle = w.windowHandle()
        state = self.state()
        if state == "mini":                 # the mini player's own frameless window
            self.framed = False
            self.place()
            return
        framed = self.on and state == "window"
        was, self.framed = self.framed, framed      # first: changing the flags has Windows measure the frame at once
        flags = handle.flags()
        if state == "window" and bool(flags & Qt.FramelessWindowHint) != self.on:
            # the window's own flags, as full screen changes them: the widget's setWindowFlags would make a new window
            handle.setFlags(flags | Qt.FramelessWindowHint if self.on else flags & ~Qt.FramelessWindowHint)
        style = _u.GetWindowLongPtrW(hwnd, GWL_STYLE)
        want = style | FRAME_STYLES if framed else style & ~FRAME_STYLES if self.on else style
        if want != style:
            _u.SetWindowLongPtrW(hwnd, GWL_STYLE, want)
        if self.on:
            m = MARGINS(1, 1, 1, 1) if framed else MARGINS(0, 0, 0, 0)       # 1 px of Windows' frame: its shadow
            _dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(m))
            dark = wintypes.DWORD(1 if theme.dark() else 0)
            _dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))   # the window menu as the look
        else:
            m = MARGINS(0, 0, 0, 0)
            _dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(m))
            theme.frame(w)
        if want != style or framed != was:      # Windows measures the frame again, as it now is
            _u.SetWindowPos(hwnd, None, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
                            | SWP_NOOWNERZORDER)
        self._say_max()
        self.place()

    # ---- where the buttons go
    def place(self):
        b, t, w = self.buttons, self.tabs, self.w
        inset = self._maximized_inset()
        if inset != self._inset:
            self._inset = inset
            w.setContentsMargins(inset)
            self._relayout.start()      # just after: in the middle of the resize, the window's layout doesn't take it
        if not (self.on and self.state() == "window"):
            b.hide()
            t.set_room(0, self.on)
            return
        row = t.isVisibleTo(w)
        b.floating = not row
        if row:
            b.set_height(max(1, t.height() - 1))           # the row's hairline stays below them
            b.move(w.width() - b.width() - inset.right(), t.mapTo(w, QPoint(0, 0)).y())
            t.set_room(b.width(), True)
            b.show()
            b.raise_()
        else:
            b.set_height(FLOAT_HEIGHT)
            b.move(w.width() - b.width() - inset.right(), inset.top())
            t.set_room(b.width(), True)
            b.raise_()
            b.update()
            if b.isVisible():               # until the pointer comes near the top again
                self._fade.start()

    def _float_near(self, y: float):
        """The pointer is over the window, y from its top: with the row hidden, the buttons show near the top."""
        b = self.buttons
        if y < FLOAT_NEAR:
            if not b.isVisible():
                b.show()
                b.raise_()
            self._fade.start()
        elif b.isVisible() and not self._fade.isActive():
            self._fade.start()

    def _float_away(self):
        b = self.buttons
        if not b.floating:
            return
        at = b.mapFromGlobal(QCursor.pos())
        if b.rect().adjusted(0, 0, 0, FLOAT_NEAR - b.height()).contains(at):
            self._fade.start()
        else:
            b.hide()

    def _lay_out(self):
        """The window laid out anew within its margins (maximized or not), and the buttons placed on the row again"""
        if not isValid(self.w):
            return
        lay = self.w.layout()
        if lay is not None:
            lay.invalidate()
            lay.activate()
        self.place()

    def _maximized_inset(self) -> QMargins:
        """How far the window hangs past what its monitor shows of it: only maximized (Windows' own frame overhang)"""
        if not (self.framed and self._hwnd and _u.IsZoomed(self._hwnd)):
            return QMargins()
        wr = wintypes.RECT()
        _u.GetWindowRect(self._hwnd, ctypes.byref(wr))
        a = work_area(wr)
        r = self.w.devicePixelRatioF()
        return QMargins(*(max(0, math.ceil(v / r)) for v in (a.left - wr.left, a.top - wr.top, wr.right - a.right, wr.bottom - a.bottom)))

    def _say_max(self):
        self.buttons.max.show_as("restore" if self.w.isMaximized() else "max")

    def eventFilter(self, o, e):
        if not isValid(self.w):             # the window is going away as Lyrelight quits: its row hides as it goes
            return False
        t = e.type()
        if o is self.tabs:
            if t in (QEvent.Show, QEvent.Hide, QEvent.Resize, QEvent.Move):
                self.place()
        elif o is self.w:
            if t == QEvent.Resize:
                self.place()
            elif t == QEvent.WindowStateChange:
                self._say_max()
                self.place()
                if not self._inset.isNull() or self._relayout.isActive():
                    self._relayout.start()
            elif t == QEvent.ActivationChange:
                for b in (self.buttons.min, self.buttons.max, self.buttons.close):
                    b.update()
        return False

    # ---- what the buttons do
    def toggle_max(self):
        """As Windows' own button does it (not Qt's showMaximized, whose sizes are for the main monitor only)"""
        hwnd = int(self.w.winId())
        _u.PostMessageW(hwnd, WM_SYSCOMMAND, SC_RESTORE if _u.IsZoomed(hwnd) else SC_MAXIMIZE, 0)

    def system_menu(self, x: int | None = None, y: int | None = None):
        """Windows' window menu (Restore, Move, Size, Minimize, Maximize, Close): below the name for Alt+Space, or where
        the row was right-clicked (x, y: the screen's own pixels)"""
        hwnd = int(self.w.winId())
        menu = _u.GetSystemMenu(hwnd, False)
        if not menu:
            return
        zoomed = bool(_u.IsZoomed(hwnd))
        for cmd, on in ((SC_RESTORE, zoomed), (SC_MOVE, not zoomed), (SC_SIZE, not zoomed), (SC_MINIMIZE, True),
                        (SC_MAXIMIZE, not zoomed), (SC_CLOSE, True)):
            _u.EnableMenuItem(menu, cmd, MF_ENABLED if on else MF_GRAYED)
        _u.SetMenuDefaultItem(menu, SC_CLOSE, False)       # Close in bold, as Windows has it
        if x is None:
            r = self.w.devicePixelRatioF()
            at = wintypes.POINT(int(8 * r), int(self.tabs.height() * r))
            _u.ClientToScreen(hwnd, ctypes.byref(at))
            x, y = at.x, at.y
        cmd = _u.TrackPopupMenuEx(menu, TPM_RETURNCMD | TPM_RIGHTBUTTON, x, y, hwnd, None)
        if cmd:
            _u.PostMessageW(hwnd, WM_SYSCOMMAND, cmd, 0)

    # ---- Windows' messages, from the window's nativeEvent; None: Qt's own handling
    def native(self, address: int) -> int | None:
        if not self.framed:
            return None
        m = wintypes.MSG.from_address(address)
        k = m.message
        if k == WM_NCHITTEST:
            return self._hit(m.lParam)
        if k == WM_NCCALCSIZE:
            return 0                        # the client area: all of the window
        if k == WM_SYSKEYDOWN and m.wParam == VK_SPACE and m.lParam & (1 << 29):    # Alt+Space
            if self.menu_opens is not None:
                self.menu_opens()
            self.system_menu()
            return 0
        mx = self.buttons.max
        if k in (WM_NCLBUTTONDOWN, WM_NCLBUTTONDBLCLK) and m.wParam == HTMAXBUTTON:
            mx.set_pointer(True, True)
            return 0                        # not Windows': it would draw a button of its own while held
        if k == WM_NCLBUTTONUP and m.wParam == HTMAXBUTTON:
            if mx.down:
                self.toggle_max()
            mx.set_pointer(True, False)
            return 0
        if k == WM_NCRBUTTONUP and m.wParam == HTCAPTION and self.tabs.isVisibleTo(self.w):
            self.system_menu(*_words(m.lParam))     # (over a picture, its own menu: Qt's context menu, as before)
            return 0
        if k == WM_NCMOUSEMOVE and m.wParam != HTMAXBUTTON or k == WM_NCMOUSELEAVE:
            mx.set_pointer(False, False)
        return None

    def _hit(self, lparam: int) -> int:
        x, y = _words(lparam)
        pt = wintypes.POINT(x, y)
        _u.ScreenToClient(self._hwnd, ctypes.byref(pt))
        r = self.w.devicePixelRatioF()
        lx, ly = pt.x / r, pt.y / r
        if not _u.IsZoomed(self._hwnd):
            e = edge(lx, ly, self.w.width(), self.w.height())
            if e:
                self.buttons.max.set_pointer(False, False)
                return e
        part = self.part(lx, ly)
        mx = self.buttons.max
        if part == HTMAXBUTTON:
            if not mx.hot:
                tme = TRACKMOUSEEVENT(size=ctypes.sizeof(TRACKMOUSEEVENT), flags=TME_LEAVE | TME_NONCLIENT, hwnd=self._hwnd)
                _u.TrackMouseEvent(ctypes.byref(tme))       # WM_NCMOUSELEAVE as the pointer goes
            mx.set_pointer(True, mx.down)
        else:
            mx.set_pointer(False, False)
        if self.buttons.floating:
            self._float_near(ly)
        return part

    def part(self, x: float, y: float) -> int:
        """What a point of the window (in its own coordinates) is, other than an edge: the maximize button, the title bar
        (the row where there's nothing to click), or the window's own"""
        p = QPoint(int(x), int(y))
        b = self.buttons
        if b.isVisible() and b.geometry().contains(p):
            return HTMAXBUTTON if b.max.geometry().translated(b.pos()).contains(p) else HTCLIENT
        t = self.tabs
        if t.isVisibleTo(self.w):
            tp = t.mapFrom(self.w, p)
            if t.rect().contains(tp):
                return HTCAPTION if t.drag_at(tp) else HTCLIENT
            return HTCLIENT
        if y < self._inset.top() + FLOAT_BAND:      # the row hidden: the top of the picture, where it has no button
            c = self.w.childAt(p)
            while c is not None and c is not self.w:
                if hasattr(c, "drag_at"):           # drawn over the picture: it says where its buttons are
                    return HTCAPTION if c.drag_at(c.mapFrom(self.w, p)) else HTCLIENT
                if isinstance(c, QOpenGLWidget):
                    return HTCAPTION
                c = c.parentWidget()
        return HTCLIENT
