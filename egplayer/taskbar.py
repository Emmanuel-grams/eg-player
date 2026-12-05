"""Lyrelight on the taskbar: previous, play or pause and next under the window's preview, how far the song or video is on
the taskbar button, and recent videos and playlists in the list a right-click on the button shows.

The work is done in egtaskbar.dll (shell/egtaskbar.c). Windows tells the window of a click on one of the buttons with
WM_COMMAND, read here from the window's nativeEvent; nothing runs on Windows' threads. The list is written on a thread of
its own, as Windows keeps it in files.

A click on an item of the list starts Lyrelight with --jump: the Lyrelight that's open plays it (tray.to_the_open_one), or a new
one starts with it.
"""
from __future__ import annotations

import ctypes
import os
import sqlite3
import sys
import threading
import winreg
from ctypes import wintypes

from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter

from . import paths, sources, theme

KEY_BUTTONS, KEY_PROGRESS, KEY_JUMP, KEY_COUNT = "taskbar/buttons", "taskbar/progress", "taskbar/jump", "taskbar/count"
KEY_REMOVED = "taskbar/removed"       # what was taken off the list by hand: it stays off
COUNTS = (1, 15)                      # how many recent videos and playlists, each; Windows shows about 10 at most
COUNT = 8
JUMP = "--jump"                       # an item of the list was clicked
PLAYLIST = "--playlist="              # followed by the music playlist's number
APP_ID = "EGPlayer.EGPlayer"          # the process's own (app.py), which the list belongs to

WM_COMMAND, WM_SETTINGCHANGE, THBN_CLICKED = 0x0111, 0x001A, 0x1800
_IDS = {0x4C01: "previous", 0x4C02: "play", 0x4C03: "next"}
_GLYPHS = {"previous": "", "play": "", "pause": "", "next": ""}
_ENABLED, _DISABLED, _HIDDEN = 0, 1, 8
_NONE, _NORMAL, _PAUSED = 0, 2, 8
_STEPS = 1000                          # the progress, in steps: no call to Windows while it hasn't moved one


def wants(qs, key: str) -> bool:
    return bool(qs.value(key, True, type=bool))


def count(qs) -> int:
    try:
        n = int(qs.value(KEY_COUNT, COUNT))
    except (TypeError, ValueError):
        n = COUNT
    return max(COUNTS[0], min(COUNTS[1], n))


def system_light() -> bool:
    """Whether Windows' own parts (the taskbar, its previews) are light: Settings, Personalization, Colors, "Windows mode"."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return bool(winreg.QueryValueEx(k, "SystemUsesLightTheme")[0])
    except OSError:
        return False


def launcher() -> tuple[str, str, str]:
    """What an item of the list starts: the program, the words before the item's own, and its icon"""
    if getattr(sys, "frozen", False):
        return sys.executable, "", sys.executable
    exe = sys.executable
    w = os.path.join(os.path.dirname(exe), "pythonw.exe")
    run = str(paths.source_root() / "run.pyw")
    return (w if os.path.exists(w) else exe), f'"{run}" ', str(paths.assets_dir() / "egplayer.ico")


def playlists(n: int) -> list[tuple[int, str]]:
    """The music library's playlists, in their order (read on the list's thread, with a connection of its own)"""
    f = paths.data_dir() / "music.db"
    if not f.exists():
        return []
    try:
        c = sqlite3.connect(f"{f.as_uri()}?mode=ro", uri=True, timeout=2)
        try:
            return [(int(i), str(name)) for i, name in
                    c.execute("SELECT id, name FROM playlists ORDER BY pos, name COLLATE NOCASE LIMIT ?", (n,))]
        finally:
            c.close()
    except sqlite3.Error:
        return []


_lib = None
_lib_lock = threading.Lock()


def _load():
    """egtaskbar.dll, loaded once (for the window's thread and the list's)"""
    global _lib
    with _lib_lock:
        if _lib is not None:
            return _lib
        d = _lib = _bind(ctypes.CDLL(str(paths.bin_dir() / "egtaskbar.dll")))
        return d


def _bind(d):
    d.egt_open.restype = d.egt_buttons.restype = d.egt_progress.restype = d.egt_jump.restype = d.egt_clear.restype = ctypes.c_int32
    d.egt_clear.argtypes = [ctypes.c_wchar_p]
    d.egt_reset.restype = d.egt_close.restype = None
    d.egt_buttons.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(wintypes.HICON),
                              ctypes.POINTER(ctypes.c_wchar_p), ctypes.POINTER(ctypes.c_uint)]
    d.egt_progress.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ulonglong, ctypes.c_ulonglong]
    d.egt_jump.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int] + [ctypes.POINTER(ctypes.c_wchar_p)] * 4 \
        + [ctypes.c_wchar_p, ctypes.c_int]
    return d


class Taskbar(QObject):
    pressed = Signal(str)          # "previous", "play" (play or pause, as it is), "next"
    schemeChanged = Signal()       # Windows changed between light and dark
    _jumpDone = Signal(list)       # from the list's thread: what was taken off it by hand

    def __init__(self, window, qs):
        super().__init__(window)
        self.w, self.qs = window, qs
        self._dll = None
        self._failed = False
        try:
            self._created_msg = ctypes.windll.user32.RegisterWindowMessageW("TaskbarButtonCreated")
        except (AttributeError, OSError):
            self._created_msg = -1
        self._ready = False            # the window's button is on the taskbar
        self._now = None               # what plays: (music, moving, pos, dur, before, after), or None
        self._shown: tuple | None = None
        self._progress: tuple | None = None
        self._icons: dict = {}         # (name, light, size) -> HICON
        self._light = system_light()   # the taskbar's look, which the buttons' signs are drawn for
        self._jump_lock = threading.Lock()
        self._jump_busy = False
        self._jump_again = False
        self._jump_last: tuple | None = None
        self._jump_timer = QTimer(self, singleShot=True, interval=1500, timeout=self._write_jump)
        self.jump_result = 0           # 1: Windows keeps no recent items, so the list shows none
        self.app_id = APP_ID
        self._jumpDone.connect(self._jump_done)

    # ---- Windows' messages, from the window's nativeEvent
    def native(self, message: int) -> bool:
        """True: the message was a click on one of the buttons, and is done with"""
        msg = wintypes.MSG.from_address(message)
        if msg.message == self._created_msg:
            QTimer.singleShot(0, self._created)
        elif msg.message == WM_COMMAND and (msg.wParam >> 16) & 0xFFFF == THBN_CLICKED and msg.wParam & 0xFFFF in _IDS:
            name = _IDS[msg.wParam & 0xFFFF]
            QTimer.singleShot(0, lambda: self.pressed.emit(name))
            return True
        elif msg.message == WM_SETTINGCHANGE:
            QTimer.singleShot(0, self._setting_changed)
        return False

    def _start(self) -> bool:
        if self._dll is not None:
            return True
        if self._failed:
            return False
        self._failed = True
        try:
            dll = _load()
            if dll.egt_open() != 0:
                return False
        except (OSError, AttributeError):
            return False
        self._failed = False
        self._dll = dll
        return True

    def _created(self):
        """The window's button was put on the taskbar: as the window shows, after the notification area, after Explorer
        started again. What was on it before is gone."""
        if self._dll is not None:
            self._dll.egt_reset()
            if self._dll.egt_open() != 0:
                return
        self._ready = True
        self._shown = self._progress = None
        self.show(self._now)

    def _setting_changed(self):
        self.schemeChanged.emit()
        light = system_light()
        if light != self._light:
            self._light = light
            self._shown = None
            self.show(self._now)

    # ---- what plays
    def show(self, now):
        """now: (music, moving, pos, dur, before, after), or None with nothing to play"""
        self._now = now
        if not self._ready or self._closing():
            return
        self._show_buttons(now)
        self._show_progress(now)

    def ticking(self) -> bool:
        """Whether the progress wants telling how it moves"""
        return self._ready and wants(self.qs, KEY_PROGRESS)

    def _closing(self) -> bool:
        return bool(getattr(self.w, "_closing", False))

    def _hwnd(self) -> int:
        return int(self.w.winId())

    def _show_buttons(self, now):
        on = wants(self.qs, KEY_BUTTONS) and now is not None
        if not on and self._shown is None:
            return                           # none were ever put there
        light = self._light
        moving = bool(now and now[1])
        shown = (on, moving, bool(now and now[4]), bool(now and now[5]), light) if on else (False,)
        if shown == self._shown or not self._start():
            return
        size = self._icon_size()
        names = ("previous", "pause" if moving else "play", "next")
        tips = ("Previous", "Pause" if moving else "Play", "Next")
        flags = (_ENABLED if now and now[4] else _DISABLED, _ENABLED, _ENABLED if now and now[5] else _DISABLED) if on else (_HIDDEN,) * 3
        icons = [self._icon(n, light, size) for n in names]
        ids = (ctypes.c_uint * 3)(*_IDS)
        harr = (wintypes.HICON * 3)(*icons)
        tarr = (ctypes.c_wchar_p * 3)(*tips)
        farr = (ctypes.c_uint * 3)(*flags)
        if self._dll.egt_buttons(self._hwnd(), 3, ids, harr, tarr, farr) >= 0:
            self._shown = shown

    def _show_progress(self, now):
        want = wants(self.qs, KEY_PROGRESS) and now is not None and now[3] and now[3] > 0
        if not want:
            p = (_NONE, 0, 0)
        else:
            p = (_NORMAL if now[1] else _PAUSED, int(max(0.0, min(1.0, now[2] / now[3])) * _STEPS), _STEPS)
        if p == self._progress or (p[0] == _NONE and self._progress is None) or not self._start():
            return
        if self._dll.egt_progress(self._hwnd(), *p) >= 0:
            self._progress = p

    def _icon_size(self) -> int:
        try:
            u = ctypes.windll.user32
            dpi = u.GetDpiForWindow(wintypes.HWND(self._hwnd())) or 96
            return int(u.GetSystemMetricsForDpi(49, dpi)) or 16       # SM_CXSMICON
        except (AttributeError, OSError):
            return 16

    def _icon(self, name: str, light: bool, size: int) -> int:
        key = (name, light, size)
        h = self._icons.get(key)
        if h is None:
            for k in [k for k in self._icons if k[1] != light or k[2] != size]:   # drawn for another look or size
                self._destroy(self._icons.pop(k))
            img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
            img.fill(Qt.transparent)
            p = QPainter(img)
            p.setRenderHint(QPainter.TextAntialiasing)
            f = theme.icon_font(max(8, round(size * .8)))
            f.setHintingPreference(QFont.PreferNoHinting)
            p.setFont(f)
            p.setPen(QColor("#1b1b1f") if light else QColor("#ffffff"))
            p.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, _GLYPHS[name])
            p.end()
            h = self._icons[key] = int(img.toHICON())
        return h

    @staticmethod
    def _destroy(h: int):
        try:
            ctypes.windll.user32.DestroyIcon(wintypes.HICON(h))
        except (AttributeError, OSError):
            pass

    # ---- the list of the right-click
    def recent_changed(self):
        """Recent videos or playlists changed: the list is written again, a moment later (one write for many changes)"""
        self._jump_timer.start()

    def _items(self) -> tuple:
        """(group, title, arguments, tooltip) of each item"""
        if not wants(self.qs, KEY_JUMP):
            return ()
        n = count(self.qs)
        gone = set(self._removed())
        rec = self.qs.value("recent", []) or []
        rec = [rec] if isinstance(rec, str) else list(rec)
        items = []
        for p in rec:
            if len([i for i in items if i[0] == "Recent videos"]) >= n:
                break
            if not isinstance(p, str) or not p or sources.is_disc(p) or not sources.there(p):
                continue
            args = f'{JUMP} "{p}\\"' if p.endswith("\\") else f'{JUMP} "{p}"'    # a \ before the quote would hide it
            if args in gone:
                continue
            name = sources.title(p) if sources.is_link(p) else os.path.basename(p.rstrip("\\/")) or p
            items.append(("Recent videos", name, args, p))
        return tuple(items)

    def _removed(self) -> list[str]:
        r = self.qs.value(KEY_REMOVED, []) or []
        return [r] if isinstance(r, str) else [x for x in r if isinstance(x, str)]

    def _write_jump(self):
        if self._closing():
            return
        with self._jump_lock:
            if self._jump_busy:
                self._jump_again = True
                return
            self._jump_busy = True
        items, n, gone = self._items(), count(self.qs), set(self._removed())
        want_lists = wants(self.qs, KEY_JUMP)
        exe, before, icon = launcher()
        threading.Thread(target=self._jump_thread, args=(items, want_lists, n, gone, exe, before, icon), daemon=True,
                         name="taskbar list").start()

    def _jump_thread(self, items, want_lists, n, gone, exe, before, icon):
        removed: list[str] = []
        try:
            items = list(items)
            if want_lists:
                for pid, name in playlists(n):
                    args = f"{JUMP} {PLAYLIST}{pid}"
                    if args not in gone:
                        items.append(("Playlists", name, args, f"Play the playlist “{name}”"))
            key = (want_lists, tuple(items))
            if key == self._jump_last:
                return
            if not want_lists:
                res = _load().egt_clear(self.app_id)          # switched off: no list at all
            else:
                res, removed = self._commit(_load(), self.app_id, items, exe, before, icon)
            if res >= 0:
                self._jump_last = key
                self.jump_result = res
        except Exception:     # the list is a nicety: nothing of it may stop the player
            pass
        finally:
            self._jumpDone.emit(removed)

    @staticmethod
    def _commit(dll, app_id, items, exe, before, icon) -> tuple[int, list[str]]:
        n = len(items)
        cats = (ctypes.c_wchar_p * max(1, n))(*[i[0] for i in items])
        titles = (ctypes.c_wchar_p * max(1, n))(*[i[1] for i in items])
        args = (ctypes.c_wchar_p * max(1, n))(*[before + i[2] for i in items])
        tips = (ctypes.c_wchar_p * max(1, n))(*[i[3] for i in items])
        buf = ctypes.create_unicode_buffer(32768)
        res = dll.egt_jump(app_id, exe, icon, n, cats, titles, args, tips, buf, len(buf))
        removed = []
        at = 0
        while at < len(buf) and buf[at] != "\0":
            end = at
            while end < len(buf) and buf[end] != "\0":
                end += 1
            word = buf[at:end]
            removed.append(word[len(before):] if before and word.startswith(before) else word)
            at = end + 1
        return res, removed

    def _jump_done(self, removed: list[str]):
        if removed:
            kept = self._removed()
            self.qs.setValue(KEY_REMOVED, (kept + [r for r in removed if r not in kept])[-200:])
        with self._jump_lock:
            self._jump_busy = False
            again, self._jump_again = self._jump_again, False
        if again:
            self._jump_timer.start()

    def forget_removed(self):
        """What was taken off the list by hand may come back"""
        self.qs.remove(KEY_REMOVED)
        self._jump_last = None
        self.recent_changed()

    def shutdown(self):
        self._jump_timer.stop()
        if self._dll is not None:
            if self._progress and self._progress[0] != _NONE:
                self._dll.egt_progress(self._hwnd(), _NONE, 0, 0)
            self._dll.egt_close()
            self._dll = None
        for h in self._icons.values():
            self._destroy(h)
        self._icons.clear()
        self._ready = False
