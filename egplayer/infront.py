"""Whether a window is the one last chosen, with nothing else above it on its monitor."""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

_u = ctypes.windll.user32
_dwm = ctypes.windll.dwmapi
for _f in (_u.GetForegroundWindow, _u.GetTopWindow, _u.GetWindow, _u.MonitorFromWindow):
    _f.restype = wintypes.HWND
_u.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
_u.GetTopWindow.argtypes = (wintypes.HWND,)
_u.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
_u.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)

GW_HWNDNEXT, CLOAKED, FRAME = 2, 14, 9            # GetWindow, DwmGetWindowAttribute
WS_EX_TRANSPARENT, WS_EX_LAYERED, LWA_ALPHA = 0x20, 0x80000, 2
# the taskbars, the desktop, and the parts of Windows' own that are there even when nothing shows of them
SHELL = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW", "NotifyIconOverflowWindow", "TopLevelWindowForOverflowXamlIsland",
         "Windows.UI.Core.CoreWindow", "ForegroundStaging", "MultitaskingViewFrame", "XamlExplorerHostIslandWindow", "EdgeUiInputTopWndClass",
         "Shell_InputSwitchTopLevelWindow", "ApplicationManager_ImmersiveShellWindow", "ApplicationFrameWindow_Hidden"}


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]


def _pid(h) -> int:
    n = wintypes.DWORD()
    _u.GetWindowThreadProcessId(h, ctypes.byref(n))
    return n.value


def _rect(h) -> wintypes.RECT:
    """What's seen of it, without the invisible edges Windows puts around frames."""
    r = wintypes.RECT()
    if _dwm.DwmGetWindowAttribute(h, FRAME, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        _u.GetWindowRect(h, ctypes.byref(r))
    return r


def _name(h) -> str:
    b = ctypes.create_unicode_buffer(256)
    _u.GetClassNameW(h, b, 256)
    return b.value


def _seen(h) -> bool:
    """Something of it can be seen: shown, not minimised, not cloaked, not made to be looked through."""
    if not _u.IsWindowVisible(h) or _u.IsIconic(h):
        return False
    c = wintypes.DWORD()
    if _dwm.DwmGetWindowAttribute(h, CLOAKED, ctypes.byref(c), ctypes.sizeof(c)) == 0 and c.value:
        return False
    ex = _u.GetWindowLongW(h, -20) & 0xFFFFFFFF
    if ex & WS_EX_TRANSPARENT:          # clicks go through it: an overlay of a game or a graphics driver
        return False
    if ex & WS_EX_LAYERED:
        alpha, flags = ctypes.c_ubyte(), wintypes.DWORD()
        if _u.GetLayeredWindowAttributes(h, None, ctypes.byref(alpha), ctypes.byref(flags)) and flags.value & LWA_ALPHA and alpha.value == 0:
            return False
    return _name(h) not in SHELL


def monitor_of(hwnd: int) -> wintypes.RECT:
    info = _MonitorInfo(size=ctypes.sizeof(_MonitorInfo))
    _u.GetMonitorInfoW(_u.MonitorFromWindow(hwnd, 2), ctypes.byref(info))
    return info.monitor


def above(hwnd: int) -> list[tuple[int, str]]:
    """The windows of other programs that are above this one on its monitor, and can be seen there."""
    m, me, out = monitor_of(hwnd), os.getpid(), []
    h, n = _u.GetTopWindow(None), 0
    while h and int(h) != int(hwnd) and n < 4000:
        n += 1
        if _pid(h) != me and _seen(h):
            r = _rect(h)
            w, t = min(r.right, m.right) - max(r.left, m.left), min(r.bottom, m.bottom) - max(r.top, m.top)
            if w > 2 and t > 2:
                out.append((int(h), _name(h)))
        h = _u.GetWindow(h, GW_HWNDNEXT)
    return out


def chosen_last(hwnd: int) -> bool:
    """The window in front, the one last clicked or switched to, is this program's."""
    fg = _u.GetForegroundWindow()
    return bool(fg) and _pid(fg) == os.getpid()


def in_front(hwnd: int) -> bool:
    try:
        return chosen_last(hwnd) and not above(hwnd)
    except OSError:
        return True
