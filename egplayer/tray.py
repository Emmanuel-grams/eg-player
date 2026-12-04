"""Lyrelight in the notification area (the system tray), and starting with Windows. Both are off until switched on in Settings
(General).

Closing the window with × (or Alt+F4) can keep Lyrelight running in the notification area: music and videos go on playing; a
click on the icon brings the window back; its menu plays, pauses, skips and quits. File → Exit always quits. Started with Windows,
Lyrelight begins in the notification area, minimized or in its window, as chosen. Started again while it waits in the notification
area, that Lyrelight's window comes back (with the files it was given) instead of a second one; while its window shows, a second
Lyrelight starts as it always has."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import sys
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
def _pipe(kind: str = "tray") -> str:
    """This user's: another user on the PC has a Lyrelight of their own. kind: "tray", listened to while in the notification
    area; "jump", the taskbar list's, listened to all the time."""
    who = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}".lower()
    return f"{paths.APP_ID}-{kind}-{hashlib.sha1(who.encode('utf-8', 'replace')).hexdigest()[:12]}"


def hand_over(files: list[str], startup: bool = False, jump: bool = False, playlist: int = 0) -> bool:
    """A Lyrelight waiting in the notification area takes over: its window comes back, with these files. True: it did. Only a
    Lyrelight in the notification area listens, so with none there this costs nothing. With jump (an item of the taskbar's
    list was clicked) a Lyrelight with its window open takes over too; playlist: the music playlist to play."""
    s = QLocalSocket()
    s.connectToServer(_pipe("jump" if jump else "tray"))
    if not s.waitForConnected(400):
        return False
    try:
        ctypes.windll.user32.AllowSetForegroundWindow(-1)   # ASFW_ANY: the one there may bring its window to the front
    except (AttributeError, OSError):
        pass
    s.write(json.dumps({"files": list(files), "startup": bool(startup), "jump": bool(jump), "playlist": int(playlist)}).encode("utf-8") + b"\n")
    s.flush()
    got = b""
    while b"\n" not in got and s.waitForReadyRead(5000):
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
        self._jump_server: QLocalServer | None = None
        self._ending = False                 # Windows is signing out or shutting down: closing closes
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
        self._listen()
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
            self._stop_listening()
            self.update()

    def listen(self):
        """From the start: a click in the taskbar's list (taskbar.py) plays in this Lyrelight"""
        if self._jump_server is None:
            self._jump_server = self._serve(_pipe("jump"))

    def quit(self):
        w = self.w
        if self.in_tray and w._asks_before_closing():
            self.show_window()
        w.close()

    def shutdown(self):
        self._stop_listening()
        if self._jump_server is not None:
            self._jump_server.close()
            self._jump_server = None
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

    # ---- a second start, while in the notification area
    def _listen(self):
        if self._server is None:
            self._server = self._serve(_pipe())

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
        while srv in (self._server, self._jump_server) and (c := srv.nextPendingConnection()) is not None:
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
        if isinstance(msg, dict) and msg.get("startup") and not jump:   # Windows starting it again: it's here already
            c.write(b"ok\n")
        else:
            self.show_window()   # first, so the new start can put it in front (Windows lets that one, not this one)
            c.write(f"ok {int(self.w.winId())} {os.getpid()}\n".encode())
            if jump:
                QTimer.singleShot(0, lambda: self.w.open_jump(files, playlist))
            elif files:
                QTimer.singleShot(0, lambda: self.w.open_given(files))
        c.flush()
        c.waitForBytesWritten(1000)
