"""Full screen without the graphics driver taking the screen over.

A window that covers a screen exactly makes OpenGL drivers switch to exclusive mode; some monitors lose their picture
for a couple of seconds then. Borderless full screen avoids it: an ordinary window without a frame, one row larger than
the screen. The extra row lies outside the screen, on a side where no other monitor is.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

from PySide6.QtCore import QMargins, QRect, Qt
from PySide6.QtGui import QGuiApplication

BORDERLESS, EXCLUSIVE = "borderless", "exclusive"

_TRANSITIONS_OFF, _CORNERS, _BORDER_COLOR = 3, 33, 34  # DwmSetWindowAttribute


def _dwm(hwnd: int, attribute: int, value: int) -> None:
    try:
        v = wintypes.DWORD(value)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), attribute, ctypes.byref(v), ctypes.sizeof(v))
    except OSError:
        pass


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]


def _monitor_rect(hwnd: int) -> wintypes.RECT:
    u = ctypes.windll.user32
    u.MonitorFromWindow.restype = wintypes.HANDLE
    info = _MonitorInfo(size=ctypes.sizeof(_MonitorInfo))
    u.GetMonitorInfoW(wintypes.HANDLE(u.MonitorFromWindow(wintypes.HWND(hwnd), 2)), ctypes.byref(info))
    return info.monitor


def outside_row(screen: QRect, others: list[QRect]) -> QMargins:
    """One pixel beyond the screen, on the first side without a neighbour."""
    for m in (QMargins(0, 0, 0, 1), QMargins(0, 1, 0, 0), QMargins(0, 0, 1, 0), QMargins(1, 0, 0, 0)):
        if not any(screen.marginsAdded(m).intersects(o) for o in others):
            return m
    return QMargins(0, 0, 0, 1)


def _restyle(window) -> None:
    """Lyrelight's top row in place of Windows' title bar (titlebar.Chrome) gives the window the styles of its new state:
    after the flags have changed, before it's maximized again"""
    chrome = getattr(window, "chrome", None)
    if chrome is not None:
        chrome.refresh()


def set_topmost(hwnd: int, on: bool) -> None:
    """Above the other windows, without making it the active one."""
    u = ctypes.windll.user32
    if bool(u.GetWindowLongW(wintypes.HWND(hwnd), -20) & 8) != on:
        u.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(-1 if on else -2), 0, 0, 0, 0, 0x0013)  # no size, no move, no activate


class Mini:
    """A small window without a frame that stays above the others."""

    def __init__(self, window):
        self.window = window
        self.active = False
        self._before = (wintypes.RECT(), False, Qt.WindowFlags(), QRect())

    def enter(self, width: int, height: int):
        w = self.window
        hwnd, handle = int(w.winId()), w.windowHandle()
        if not self.active:
            maxed = w.isMaximized()
            _dwm(hwnd, _TRANSITIONS_OFF, 1)
            if maxed:
                w.setWindowState(Qt.WindowNoState)
            normal = wintypes.RECT()
            ctypes.windll.user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(normal))
            self._before = (normal, maxed, handle.flags(), w.geometry())
            self.active = True
            handle.setFlags(self._before[2] | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
            _restyle(w)
        area = (w.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        w.setGeometry(area.right() - width - 20, area.bottom() - height - 20, width, height)

    def leave(self):
        w = self.window
        if not self.active:
            return
        r, maxed, flags, geometry = self._before
        self.active = False
        hwnd = int(w.winId())
        w.windowHandle().setFlags(flags)
        _restyle(w)
        w.setGeometry(geometry)  # Qt has to know the size at once: it would give the larger layout its minimum size
        # -2: no longer above the others
        ctypes.windll.user32.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(-2), r.left, r.top, r.right - r.left, r.bottom - r.top, 0x0030)
        if maxed:
            w.showMaximized()
        _dwm(hwnd, _TRANSITIONS_OFF, 0)


class Borderless:
    def __init__(self, window, layout):
        self.window = window
        self.layout = layout      # its margins keep the picture exactly as large as the screen
        self.active = False
        self._before = (wintypes.RECT(), False, Qt.WindowFlags())

    def enter(self):
        w = self.window
        if self.active:
            return
        hwnd, handle = int(w.winId()), w.windowHandle()
        screen = (w.screen() or QGuiApplication.primaryScreen())
        area = screen.geometry()
        maxed = w.isMaximized()
        _dwm(hwnd, _TRANSITIONS_OFF, 1)
        if maxed:
            w.setWindowState(Qt.WindowNoState)
        normal = wintypes.RECT()  # Windows' own rectangle: Qt's is off by the frame while the frame comes and goes
        ctypes.windll.user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(normal))
        self._before = (normal, maxed, handle.flags())
        self.active = True
        _dwm(hwnd, _CORNERS, 1)
        _dwm(hwnd, _BORDER_COLOR, 0xFFFFFFFE)
        row = outside_row(area, [s.geometry() for s in QGuiApplication.screens() if s is not screen])
        self.layout.setContentsMargins(row)
        handle.setFlags(self._before[2] | Qt.FramelessWindowHint)  # the widget's own setWindowFlags would recreate the window
        _restyle(w)
        w.setGeometry(area.marginsAdded(row))
        self._cover(hwnd)
        w.raise_()
        w.activateWindow()

    @staticmethod
    def _cover(hwnd: int):
        """With fractional scaling, rounding could leave a gap: never smaller than the screen, never exactly its size."""
        u = ctypes.windll.user32
        r, m = wintypes.RECT(), _monitor_rect(hwnd)
        u.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
        left, top, right, bottom = min(r.left, m.left), min(r.top, m.top), max(r.right, m.right), max(r.bottom, m.bottom)
        if (left, top, right, bottom) == (m.left, m.top, m.right, m.bottom):
            bottom += 1
        if (left, top, right, bottom) != (r.left, r.top, r.right, r.bottom):
            u.SetWindowPos(wintypes.HWND(hwnd), None, left, top, right - left, bottom - top, 0x0014)  # no z-order, no activate

    def leave(self, maximized: bool | None = None):
        w = self.window
        if not self.active:
            return
        hwnd = int(w.winId())
        r, maxed, flags = self._before
        self.active = False
        self.layout.setContentsMargins(0, 0, 0, 0)
        w.windowHandle().setFlags(flags)
        _restyle(w)
        ctypes.windll.user32.SetWindowPos(wintypes.HWND(hwnd), None, r.left, r.top, r.right - r.left, r.bottom - r.top, 0x0034)
        if maxed if maximized is None else maximized:
            w.showMaximized()
        _dwm(hwnd, _CORNERS, 0)
        _dwm(hwnd, _BORDER_COLOR, 0xFFFFFFFF)
        _dwm(hwnd, _TRANSITIONS_OFF, 0)
