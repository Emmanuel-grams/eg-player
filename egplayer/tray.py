"""Lyrelight in the notification area (the system tray), and starting with Windows. Both are off until switched on in Settings
(General).

Closing the window with × (or Alt+F4) can keep Lyrelight running in the notification area: music and videos go on playing; a
click on the icon brings the window back; its menu plays, pauses, skips and quits. File → Exit always quits. Started with Windows,
Lyrelight begins in the notification area, minimized or in its window, as chosen.

Lyrelight is one: started again while it's open (a video or song opened in Explorer, an item of the taskbar's list, the Start
menu), the open one plays what it was given in its window, which comes forward (back from the notification area too), and no
second Lyrelight opens."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import sys
import time
import winreg
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget

from . import paths

STARTUP = "--startup"           # what Windows starts it with
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"   # Windows' own on/off for it (Task Manager, Settings)
HOW = ("tray", "min", "window")  # how it starts with Windows
TOLD = "window/tray_told"       # the note about where it went, shown once


# ------------------------------------------------------------------------------------------- starting with Windows
def startup_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" {STARTUP}'
    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = pyw if pyw.exists() else Path(sys.executable)
    return f'"{exe}" "{paths.source_root() / "run.pyw"}" {STARTUP}'


def starts_with_windows() -> bool:
    """Whether Windows starts Lyrelight when you sign in: its entry is there, and not switched off in Windows' list"""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as k:
            winreg.QueryValueEx(k, paths.APP_NAME)
    except OSError:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED) as k:
            data, _ = winreg.QueryValueEx(k, paths.APP_NAME)
    except OSError:
        return True
    return not (isinstance(data, bytes) and data and data[0] & 1)   # 02: on, 03: switched off


def set_starts_with_windows(on: bool):
    """Raises OSError when the registry can't be written"""
    if on:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, paths.APP_NAME, 0, winreg.REG_SZ, startup_command())
    else:
        _delete(RUN)
    _delete(APPROVED)   # switched off in Windows' list once: switched on here, it's on again


def _delete(sub: str):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, paths.APP_NAME)
    except FileNotFoundError:
        pass


def start_how(qs) -> str:
    how = str(qs.value("window/start_how", "tray"))
    return how if how in HOW else "tray"


# ------------------------------------------------------------------------------------------- a second start
def _pipe(kind: str = "open") -> str:
    """This user's: another user on the PC has a Lyrelight of their own. kind: "open", the pipe the open Lyrelight listens to
    all the time; "one", the name it holds while it's open (claim)."""
    who = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}".lower()
    return f"{paths.APP_ID}-{kind}-{hashlib.sha1(who.encode('utf-8', 'replace')).hexdigest()[:12]}"


_held: int | None = None   # the name that says a Lyrelight is open, held by this one (claim)


def claim() -> bool:
    """Whether this start is the one Lyrelight: the first to take the name, held until release (or the process ends). False:
    another Lyrelight holds it, open or still starting."""
    global _held
    if _held:
        return True
    try:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateMutexW.restype = ctypes.c_void_p
        k.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
        k.CloseHandle.argtypes = (ctypes.c_void_p,)
        h = k.CreateMutexW(None, 0, "Local\\" + _pipe("one"))
        if not h:
            return True                 # can't tell: this start goes on as before
        if ctypes.get_last_error() == 183:   # ERROR_ALREADY_EXISTS
            k.CloseHandle(h)            # not kept, or the name would stay after the other one closes
            return False
        _held = h
        return True
    except (AttributeError, OSError):
        return True


def release():
    """This Lyrelight is closing: the next start is the one"""
    global _held
    h, _held = _held, None
    if h:
        try:
            k = ctypes.WinDLL("kernel32")
            k.CloseHandle.argtypes = (ctypes.c_void_p,)
            k.CloseHandle(h)
        except (AttributeError, OSError):
            pass


def to_the_open_one(files: list[str], startup: bool = False, jump: bool = False, playlist: int = 0, wait: float = 15.0) -> bool:
    """Lyrelight is one. True: a Lyrelight was open and takes these (this start ends). One that's still starting (several files
    opened together in Explorer start Lyrelight once for each) is waited for, up to wait seconds, until it listens. False: none
    there, and this start is the one now (claim); or the one there didn't answer in time: then a window of this start's own,
    so what was opened still opens."""
    if hand_over(files, startup, jump, playlist):
        return True
    end = time.monotonic() + wait
    while not claim():
        if time.monotonic() > end:
            return False
        time.sleep(.15)
        if hand_over(files, startup, jump, playlist):
            return True
    return False


def born() -> float:
    """When this process was started (seconds since 1970): starts Explorer made together, for files opened together, are
    milliseconds apart"""
    try:
        k = ctypes.windll.kernel32
        k.GetCurrentProcess.restype = ctypes.c_void_p
        t = [ctypes.c_ulonglong() for _ in range(4)]   # FILETIMEs: created, exited, kernel, user
        if k.GetProcessTimes(ctypes.c_void_p(k.GetCurrentProcess()), *(ctypes.byref(x) for x in t)):
            return t[0].value / 1e7 - 11644473600
    except (AttributeError, OSError):
        pass
    return time.time()


def hand_over(files: list[str], startup: bool = False, jump: bool = False, playlist: int = 0) -> bool:
    """The open Lyrelight takes over: its window comes forward and plays these files. True: it did. jump: an item of the
    taskbar's list was clicked (playlist: the music playlist to play)."""
    s = QLocalSocket()
    s.connectToServer(_pipe())
    if not s.waitForConnected(400):
        return False
    try:
        ctypes.windll.user32.AllowSetForegroundWindow(-1)   # ASFW_ANY: the one there may bring its window to the front
    except (AttributeError, OSError):
        pass
    s.write(json.dumps({"files": list(files), "startup": bool(startup), "jump": bool(jump), "playlist": int(playlist),
                        "born": born()}).encode("utf-8") + b"\n")
    s.flush()
    got = b""
    while b"\n" not in got and s.waitForReadyRead(15000):   # one still starting answers once its window is up
        got += bytes(s.readAll())
    s.disconnectFromServer()
    words = got.split(b"\n", 1)[0].split()
    if not words or words[0] != b"ok":
        return False
    if len(words) >= 3 and words[1].isdigit() and words[2].isdigit():   # its window, shown again, and that Lyrelight's process
        _bring_forward(int(words[1]), int(words[2]))
    return True


def ours(hwnd: int, pid: int) -> bool:
    """Whether hwnd is a window, and one of that process"""
    u = ctypes.windll.user32
    if not u.IsWindow(ctypes.c_void_p(hwnd)):
        return False
    owner = ctypes.c_ulong()
    u.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(owner))
    return owner.value == pid


def _bring_forward(hwnd: int, pid: int):
    """Windows lets the program you just started put a window in front, not one that waits in the background (that one only
    makes its taskbar button flash): so this start puts the window of the Lyrelight that was waiting in front, then goes"""
    if not ours(hwnd, pid):
        return
    u = ctypes.windll.user32
    if u.IsIconic(ctypes.c_void_p(hwnd)):
        u.ShowWindow(ctypes.c_void_p(hwnd), 9)   # SW_RESTORE
    u.SetForegroundWindow(ctypes.c_void_p(hwnd))


# ------------------------------------------------------------------------------------------- the icon
class Tray(QObject):
    """The icon in the notification area, and the window going there and coming back"""

    def __init__(self, window):
        super().__init__(window)
        self.w = window
        self.in_tray = False
        self.icon: QSystemTrayIcon | None = None
        self.menu: QMenu | None = None
        self._others: list[QWidget] = []     # the app's other windows, hidden with it
        self._server: QLocalServer | None = None
        self._given: list[tuple[list[str], float | None]] = []   # files from other starts and when each began, opened a moment later
        self._given_timer = QTimer(self, singleShot=True, interval=500, timeout=self._open_given)
        self._group: tuple[float | None, list[str], int] = (None, [], 0)   # the files opened last: when their starts began, how many
        self._ending = False                # Windows is signing out or shutting down: closing closes
        self._tip = QTimer(self, interval=2000, timeout=self._update_tip)
        app = QApplication.instance()
        if app is not None and hasattr(app, "commitDataRequest"):
            app.commitDataRequest.connect(self._session_ends)
        self.update()

    # ---- settings
    @staticmethod
    def available() -> bool:
        return QSystemTrayIcon.isSystemTrayAvailable()

    def close_to_tray(self) -> bool:
        return bool(self.w.qs.value("window/close_to_tray", False, type=bool))

    def set_close_to_tray(self, on: bool):
        self.w.qs.setValue("window/close_to_tray", bool(on))
        self.update()
        self.w._tray_keys()

    def set_starts_with_windows(self, on: bool):
        try:
            set_starts_with_windows(on)
        except OSError as e:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self.w._settings_dialog or self.w, paths.APP_NAME, f"Windows' list of programs to start couldn't be changed:\n{e}")

    # ---- closing
    def keeps(self, e) -> bool:
        """Whether closing the window (× or Alt+F4, from Windows: not File → Exit) only hides it here"""
        w = self.w
        return (e.spontaneous() and self.close_to_tray() and self.available() and not self._ending
                and not w._updating and not w._closing)

    def _session_ends(self, *_):
        self._ending = True
        QTimer.singleShot(30000, self._still_here)

    def _still_here(self):
        self._ending = False   # signing out was called off

    # ---- going and coming back
    def hide_window(self, tell: bool = True):
        w = self.w
        w._leave_for_tray()
        self._others = [x for x in QApplication.topLevelWidgets() if x is not w and x.isVisible() and self._ours(x)]
        for x in self._others:
            x.hide()
        w.hide()
        self.in_tray = True
        self.update()
        w._update_awake()
        if tell and self.icon is not None and not w.qs.value(TOLD, False, type=bool):
            w.qs.setValue(TOLD, True)
            self.icon.showMessage(paths.APP_NAME, "Still here: music and videos go on playing. Click the icon to bring the window "
                                  "back; right-click it to quit.", QApplication.windowIcon(), 7000)

    @staticmethod
    def _ours(x: QWidget) -> bool:
        if isinstance(x, QMenu) or x.windowFlags() & Qt.WindowTransparentForInput:   # menus; the shades over other monitors
            return False
        return x.windowType() in (Qt.Window, Qt.Dialog, Qt.Tool)

    def show_window(self):
        w = self.w
        mini = w._music.mini if w._music is not None else None
        if not self.in_tray and mini is not None and mini.isVisible():   # the mini player stands for the window
            w._music_mini()
            return
        others, self._others = self._others, []
        w.show()
        if w.isMinimized():
            w.setWindowState(w.windowState() & ~Qt.WindowMinimized)
        for x in others:
            try:
                x.show()
            except RuntimeError:   # gone meanwhile
                pass
        w.raise_()
        w.activateWindow()

    def window_shown(self):
        """The window shows again, by whatever way"""
        if self.in_tray:
            self.in_tray = False
            self.update()

    def listen(self, started_with: list[str] = ()):
        """From the start, all the time: what another start is given (a file opened in Explorer, a click in the taskbar's
        list) plays in this Lyrelight. started_with: the files this one was started with"""
        claim()
        self._group = (born(), list(started_with), 1) if started_with else (None, [], 0)
        if self._server is None:
            self._server = self._serve(_pipe())

    def quit(self):
        w = self.w
        if self.in_tray and w._asks_before_closing():
            self.show_window()
        w.close()

    def shutdown(self):
        self._stop_listening()
        release()
        self._given_timer.stop()
        self._tip.stop()
        if self.icon is not None:
            self.icon.hide()

    # ---- the icon and its menu
    def update(self):
        want = self.available() and (self.in_tray or self.close_to_tray()) and not self.w._closing
        if want:
            if self.icon is None:
                self.icon = QSystemTrayIcon(QApplication.windowIcon(), self)
                self.menu = QMenu()
                self.menu.aboutToShow.connect(self._fill)
                self.icon.setContextMenu(self.menu)
                self.icon.activated.connect(self._clicked)
                self._fill()
            self._update_tip()
            self.icon.show()
            self._tip.start()
        elif self.icon is not None:
            self.icon.hide()
            self._tip.stop()

    def _clicked(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_window()
        elif reason == QSystemTrayIcon.MiddleClick:
            self.toggle()

    def now(self) -> tuple[str, str | None, bool]:
        """What plays or was last played: its name, music or video (None: nothing), whether it plays"""
        w = self.w
        p = w._music
        if w._music_first and p is not None and p.player.now() is not None:
            r, pl = p.player.now(), p.player
            name = " – ".join(x for x in (getattr(r, "artist", ""), getattr(r, "title", "")) if x)
            return name or os.path.basename(r.path), "music", bool(pl.playing and not pl.paused)
        v = w.viewer
        if v.has_file:
            return w._nice_title(), "video", not v.paused and not v.eof
        return "", None, False

    def _fill(self):
        m = self.menu
        m.clear()
        a = m.addAction(f"Show {paths.APP_NAME}", self.show_window)
        f = a.font()
        f.setBold(True)
        a.setFont(f)
        m.addSeparator()
        name, kind, playing = self.now()
        if name:
            t = m.addAction((name if len(name) <= 60 else name[:59] + "…").replace("&", "&&"))
            t.setEnabled(False)
        for text, do in (("Pause" if playing else "Play", self.toggle), ("Previous", lambda: self._key("previous")),
                         ("Next", lambda: self._key("next"))):
            m.addAction(text, do).setEnabled(kind is not None)
        m.addAction("Surprise me", self.surprise)
        m.addSeparator()
        m.addAction(f"Quit {paths.APP_NAME}", self.quit)

    def surprise(self):
        """A song from anywhere, played now, the window left where it is (a video that plays is paused, as when music starts)"""
        self.w.music.surprise()

    def toggle(self):
        _name, kind, playing = self.now()
        if kind == "music":
            self.w._music.player.toggle()
        elif kind == "video":
            self.w._on_media_key("pause" if playing else "play")

    def _key(self, what: str):
        if self.now()[1] is not None:
            self.w._on_media_key(what)

    def _update_tip(self):
        if self.icon is None:
            return
        name, kind, playing = self.now()
        tip = paths.APP_NAME + (f"\n{'' if playing else 'Paused: '}{name}" if name else "")
        tip = tip if len(tip) <= 120 else tip[:119] + "…"   # Windows shows 127 characters at most
        if self.icon.toolTip() != tip:
            self.icon.setToolTip(tip)

    # ---- another start
    def _serve(self, name: str) -> QLocalServer | None:
        srv = QLocalServer(self)
        srv.setSocketOptions(QLocalServer.UserAccessOption)
        if not srv.listen(name):
            srv.deleteLater()
            return None
        srv.newConnection.connect(lambda: self._arrived(srv))
        return srv

    def _stop_listening(self):
        if self._server is not None:
            self._server.close()
            self._server.deleteLater()
            self._server = None

    def _arrived(self, srv: QLocalServer):
        while srv is self._server and (c := srv.nextPendingConnection()) is not None:
            c.setParent(self)   # the server goes as soon as the window shows; the answer still has to get there
            c.setProperty("got", b"")
            c.readyRead.connect(lambda c=c: self._read(c))
            c.disconnected.connect(c.deleteLater)
            if c.bytesAvailable():
                self._read(c)

    def _read(self, c: QLocalSocket):
        got = bytes(c.property("got") or b"") + bytes(c.readAll())
        c.setProperty("got", got)
        if b"\n" not in got:
            if len(got) > 1 << 20:
                c.abort()
            return
        try:
            msg = json.loads(got.split(b"\n", 1)[0].decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            c.abort()
            return
        files = [f for f in (msg.get("files") or []) if isinstance(f, str)] if isinstance(msg, dict) else []
        jump = isinstance(msg, dict) and bool(msg.get("jump"))
        playlist = msg.get("playlist") if isinstance(msg, dict) and isinstance(msg.get("playlist"), int) else 0
        began = msg.get("born") if isinstance(msg, dict) and isinstance(msg.get("born"), (int, float)) else None
        if self.w._closing or self.w._updating:   # going: the other start opens a window of its own
            c.write(b"no\n")
        elif isinstance(msg, dict) and msg.get("startup") and not jump:   # Windows starting it again: it's here already
            c.write(b"ok\n")
        else:
            self.show_window()   # first, so the new start can put it in front (Windows lets that one, not this one)
            c.write(f"ok {int(self.w.winId())} {os.getpid()}\n".encode())
            if jump:
                QTimer.singleShot(0, lambda: self.w.open_jump(files, playlist))
            elif files:
                self._given.append((files, began))
                self._given_timer.start()
        c.flush()
        c.waitForBytesWritten(1000)

    def _open_given(self):
        """Files from other starts. Several files opened together in Explorer start Lyrelight once for each, all in the same
        moment; those starts get here one by one, in no order, over a second or two (or wait for this one to start, when it
        was one of them). Starts begun within a second of each other are one opening: one list, in name order, opened again as
        more of it comes. A file opened later is an opening of its own and plays instead."""
        given, self._given = self._given, []
        g_born, g_files, g_n = self._group
        for files, began in given:
            if began is not None and g_born is not None and abs(began - g_born) < 1.0:
                g_files, g_n = g_files + files, g_n + 1
            else:
                g_born, g_files, g_n = began, list(files), 1
        self._group = (g_born, g_files, g_n)
        files = sorted(dict.fromkeys(g_files), key=_natural) if g_n > 1 else g_files
        if files:
            self.w.open_given(files)


def _natural(path: str):
    """Name order as Explorer shows it: 2 before 10"""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", path.casefold())]
