"""MilkDrop: pictures moved by the music, drawn by projectM 4.1 (bin\\projectm\\projectM-4.dll, LGPL 2.1, Lyrelight's own build of
it with GLEW and shell\\egprojectm.cpp) from the presets in bin\\milkdrop\\presets.zip (Cream of the Crop) and the textures beside it.

The music reaches it from the sound engine's tap: what was played since the last picture. Flashing is dimmed by the flash guard
(flash.py) unless it's switched off. A preset that fails is noted and never chosen again; it never stops the music."""
from __future__ import annotations

import ctypes
import os
import random
import time
import zipfile
from ctypes import c_bool, c_char_p, c_double, c_float, c_int, c_size_t, c_uint, c_void_p

from PySide6.QtCore import QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QSurfaceFormat
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from .. import paths
from ..flash import FlashGuard

TRANSITIONS = "! Transition"     # Cream of the Crop's fades to black, for between presets: not chosen on their own
SECONDS = 20                     # how long a preset stays, unless it's changed in Settings
SOFT = 2.5                       # seconds one preset blends into the next
FAILED_KEPT = 500
_dll = None
_dll_error = ""


def folder():
    return paths.bin_dir() / "milkdrop"


def dll_path():
    return paths.bin_dir() / "projectm" / "projectM-4.dll"


def available() -> bool:
    """Whether this copy of Lyrelight has MilkDrop: the DLL and the presets"""
    return dll_path().exists() and (folder() / "presets.zip").exists()


def library():
    """projectM, loaded once; None if it can't be (and why, in _dll_error)"""
    global _dll, _dll_error
    if _dll is not None or _dll_error:
        return _dll
    try:
        d = ctypes.CDLL(str(dll_path()))
        h = c_void_p
        for name, res, args in (
                ("eg_pm_gl_init", c_int, ()), ("eg_pm_render", c_int, (h, c_uint)), ("eg_pm_load", c_int, (h, c_char_p, c_int)),
                ("eg_pm_create", h, ()), ("eg_pm_destroy", None, (h,)),
                ("projectm_set_window_size", None, (h, c_size_t, c_size_t)),
                ("projectm_pcm_add_float", None, (h, ctypes.POINTER(c_float), c_uint, c_int)),
                ("projectm_pcm_get_max_samples", c_uint, ()),
                ("projectm_set_texture_search_paths", None, (h, ctypes.POINTER(c_char_p), c_size_t)),
                ("projectm_set_preset_duration", None, (h, c_double)),
                ("projectm_set_soft_cut_duration", None, (h, c_double)),
                ("projectm_set_hard_cut_enabled", None, (h, c_bool)),
                ("projectm_set_preset_locked", None, (h, c_bool)),
                ("projectm_set_fps", None, (h, ctypes.c_int32)),
                ("projectm_set_aspect_correction", None, (h, c_bool)),
                ("projectm_set_beat_sensitivity", None, (h, c_float)),
                ("projectm_set_preset_switch_requested_event_callback", None, (h, c_void_p, c_void_p)),
                ("projectm_set_preset_switch_failed_event_callback", None, (h, c_void_p, c_void_p))):
            f = getattr(d, name)
            f.restype, f.argtypes = res, list(args)
        _dll = d
    except (OSError, AttributeError) as e:
        _dll_error = str(e) or "projectM-4.dll can't be loaded"
    return _dll


REQUESTED = ctypes.CFUNCTYPE(None, c_bool, c_void_p)
FAILED = ctypes.CFUNCTYPE(None, c_char_p, c_char_p, c_void_p)


def short_path(p: str) -> bytes:
    """A folder as projectM can read it (it takes the system's code page): the short form when the name has other letters"""
    try:
        return p.encode("ascii")
    except UnicodeEncodeError:
        buf = ctypes.create_unicode_buffer(1024)
        if ctypes.windll.kernel32.GetShortPathNameW(p, buf, 1024):
            try:
                return buf.value.encode("ascii")
            except UnicodeEncodeError:
                pass
        return p.encode("mbcs", "replace")


def title_of(name: str) -> str:
    """A preset's name as shown: its file name without .milk"""
    base = name.rsplit("/", 1)[-1]
    return base[:-5] if base.lower().endswith(".milk") else base


def kind_of(name: str) -> str:
    """Its kind: the folders it's in ("Dancer › Aurora")"""
    return " › ".join(name.split("/")[:-1])


class Presets:
    """The presets in presets.zip: which kinds are wanted, those hidden and those that failed, and what was shown before"""

    def __init__(self, qs: QSettings, zip_path: str | None = None):
        self.qs = qs
        self.path = zip_path or str(folder() / "presets.zip")
        self._zip: zipfile.ZipFile | None = None
        self.names: list[str] = []
        self.hidden = set(self._list("music/milkdrop_hidden"))
        self.failed = set(self._list("music/milkdrop_failed"))
        self.kind = str(qs.value("music/milkdrop_kind", "") or "")
        self.history: list[str] = []
        self.at = -1

    def _list(self, key: str) -> list[str]:
        v = self.qs.value(key, [])
        if isinstance(v, str):
            v = [v] if v else []
        return [str(x) for x in (v or [])]

    def open(self) -> bool:
        if self._zip is not None:
            return True
        try:
            self._zip = zipfile.ZipFile(self.path)
        except (OSError, zipfile.BadZipFile):
            return False
        self.names = sorted(n for n in self._zip.namelist() if n.lower().endswith(".milk"))
        return True

    def close(self):
        if self._zip is not None:
            self._zip.close()
            self._zip = None

    def kinds(self) -> list[str]:
        """The top folders, each once (not the transitions)"""
        return sorted({n.split("/", 1)[0] for n in self.names if "/" in n} - {TRANSITIONS}, key=str.casefold)

    def set_kind(self, kind: str):
        self.kind = kind if kind in self.kinds() else ""
        self.qs.setValue("music/milkdrop_kind", self.kind)

    def pool(self) -> list[str]:
        out = [n for n in self.names if not n.startswith(TRANSITIONS + "/") and n not in self.hidden and n not in self.failed]
        if self.kind:
            kept = [n for n in out if n.startswith(self.kind + "/")]
            out = kept or out
        return out

    def pick(self) -> str | None:
        """Another one, at random, not one of the last 50"""
        pool = self.pool()
        if not pool:
            return None
        recent = set(self.history[-50:])
        fresh = [n for n in pool if n not in recent]
        return random.choice(fresh or pool)

    def next(self) -> str | None:
        """Forward: again through what was shown after going back, else a new one"""
        if self.at + 1 < len(self.history):
            self.at += 1
            n = self.history[self.at]
            if n in self.hidden or n in self.failed:
                del self.history[self.at]
                self.at -= 1
                return self.next()
            return n
        n = self.pick()
        if n is not None:
            self.history.append(n)
            del self.history[:-200]
            self.at = len(self.history) - 1
        return n

    def previous(self) -> str | None:
        while self.at > 0:
            self.at -= 1
            n = self.history[self.at]
            if n not in self.hidden and n not in self.failed:
                return n
        return None

    def now(self) -> str | None:
        return self.history[self.at] if 0 <= self.at < len(self.history) else None

    def data(self, name: str) -> bytes | None:
        if not self.open():
            return None
        try:
            return self._zip.read(name)
        except (KeyError, OSError, zipfile.BadZipFile):
            return None

    def hide(self, name: str):
        """Not this one: never again (Settings can bring them all back)"""
        self.hidden.add(name)
        self.qs.setValue("music/milkdrop_hidden", sorted(self.hidden))

    def unhide_all(self):
        self.hidden.clear()
        self.qs.setValue("music/milkdrop_hidden", [])

    def fail(self, name: str):
        self.failed.add(name)
        kept = sorted(self.failed)[:FAILED_KEPT]
        self.qs.setValue("music/milkdrop_failed", kept)


def _get_proc(_ctx, name: bytes) -> int:
    """OpenGL's functions, for the flash guard"""
    gl = ctypes.WinDLL("opengl32")
    wgl = gl.wglGetProcAddress
    wgl.restype, wgl.argtypes = c_void_p, [c_char_p]
    addr = wgl(name)
    if not addr or addr in (1, 2, 3, ctypes.c_void_p(-1).value):
        k = ctypes.WinDLL("kernel32")
        k.GetProcAddress.restype, k.GetProcAddress.argtypes = c_void_p, [c_void_p, c_char_p]
        addr = k.GetProcAddress(gl._handle, name)
    return addr or 0


class MilkDropView(QOpenGLWidget):
    """The pictures. `failed`: why it can't draw at all; `changed`: another preset is showing (its name in the zip)"""
    failed = Signal(str)
    changed = Signal(str)

    def __init__(self, player, presets: Presets, guard: bool = True, seconds: int = SECONDS, parent=None):
        super().__init__(parent)
        f = QSurfaceFormat(QSurfaceFormat.defaultFormat())
        f.setVersion(3, 3)                                    # projectM's shaders are GLSL 3.30; the flash guard's 1.30
        f.setProfile(QSurfaceFormat.CompatibilityProfile)
        f.setDepthBufferSize(0)
        self.setFormat(f)
        self.player, self.presets = player, presets
        self.guard_on, self.seconds = guard, seconds
        self.pm = None
        self.error = ""
        self._guard: FlashGuard | None = None
        self._size = (0, 0)
        self._last = time.perf_counter()
        self._want: str | None = None        # load this one at the next picture ("" : another at random)
        self._smooth = True
        self._switch = False                 # projectM asks for another
        self._failed_now: list[str] = []
        self._cb_req = REQUESTED(self._requested)
        self._cb_fail = FAILED(self._on_fail)
        self._most = 576
        self._timer = QTimer(self, interval=16, timeout=self.update)
        self._timer.setTimerType(Qt.PreciseTimer)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.setAccessibleName("MilkDrop")
        self.frames = 0

    # ---- what can be asked of it
    def next(self, smooth: bool = True):
        self._want, self._smooth = "+", smooth
        self.update()

    def previous(self):
        self._want, self._smooth = "-", False
        self.update()

    def show_preset(self, name: str, smooth: bool = False):
        self._want, self._smooth = name, smooth
        self.update()

    def set_seconds(self, seconds: int):
        """How long a preset stays; 0: until another is asked for"""
        self.seconds = seconds
        if self.pm is not None:
            d = library()
            self.makeCurrent()
            d.projectm_set_preset_locked(self.pm, seconds <= 0)
            d.projectm_set_preset_duration(self.pm, float(max(5, seconds or SECONDS)))
            self.doneCurrent()

    def set_guard(self, on: bool):
        self.guard_on = on
        self.update()

    @property
    def guard_level(self) -> float:
        return self._guard.level if self._guard is not None and self.guard_on else 0.0

    # ---- Qt
    def showEvent(self, e):
        super().showEvent(e)
        self._last = time.perf_counter()
        self._timer.start()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def initializeGL(self):
        ctx = self.context()
        if ctx is not None:
            ctx.aboutToBeDestroyed.connect(self._release)

    def _start(self):
        d = library()
        if d is None:
            self._fail_all(f"MilkDrop can't be loaded ({_dll_error}).")
            return
        if not self.presets.open() or not self.presets.names:
            self._fail_all("The MilkDrop presets are missing from Lyrelight's folder. Installing Lyrelight again brings them back.")
            return
        if not d.eg_pm_gl_init():
            self._fail_all("This graphics card or its driver can't draw MilkDrop: it needs OpenGL 3.3.")
            return
        pm = d.eg_pm_create()
        if not pm:
            self._fail_all("MilkDrop couldn't start.")
            return
        self.pm = pm
        self._most = max(64, min(2048, int(d.projectm_pcm_get_max_samples())))
        tex = (c_char_p * 1)(short_path(str(folder() / "textures")))
        d.projectm_set_texture_search_paths(pm, tex, 1)
        d.projectm_set_hard_cut_enabled(pm, False)        # cuts on the beat: sudden, and bright
        d.projectm_set_soft_cut_duration(pm, SOFT)
        d.projectm_set_aspect_correction(pm, True)
        screen = self.screen()
        hz = round(screen.refreshRate()) if screen is not None else 60
        # what it's told is what it gets: a picture every 16 ms (about 60 a second), fewer on a slower screen. Presets that move
        # by the picture would crawl if told more (a 520 Hz screen drew 62 a second, told 144)
        d.projectm_set_fps(pm, max(30, min(60, hz or 60)))
        d.projectm_set_preset_switch_requested_event_callback(pm, ctypes.cast(self._cb_req, c_void_p), None)
        d.projectm_set_preset_switch_failed_event_callback(pm, ctypes.cast(self._cb_fail, c_void_p), None)
        d.projectm_set_preset_locked(pm, self.seconds <= 0)
        d.projectm_set_preset_duration(pm, float(max(5, self.seconds or SECONDS)))
        if self._want is None:
            self._want, self._smooth = "+", False

    def _fail_all(self, why: str):
        self.error = why
        QTimer.singleShot(0, lambda: self.failed.emit(why))

    def _release(self):
        """Its OpenGL goes: projectM with it (current, as projectM frees what it made)"""
        if self.pm is not None:
            self.makeCurrent()
            library().eg_pm_destroy(self.pm)
            self.pm = None
            self._guard = None
            self._size = (0, 0)
            self.doneCurrent()

    def shutdown(self):
        self._timer.stop()
        self._release()

    # ---- callbacks from projectM, inside a picture
    def _requested(self, _hard, _user):
        self._switch = True

    def _on_fail(self, _file, message, _user):
        self._failed_now.append((message or b"").decode("utf-8", "replace"))

    # ---- a picture
    def _load(self, name: str | None, smooth: bool) -> bool:
        if name is None:
            return False
        data = self.presets.data(name)
        self._failed_now.clear()
        ok = data is not None and b"\0" not in data and library().eg_pm_load(self.pm, data, int(smooth)) and not self._failed_now
        if not ok:
            self.presets.fail(name)
            return False
        self.changed.emit(name)
        return True

    def _choose(self):
        want, self._want = self._want, None
        smooth = self._smooth
        for _ in range(12):                    # a few that fail in a row are passed over
            if want == "-":
                name = self.presets.previous()
                if name is None:
                    return
            elif want == "+" or want == "":
                name = self.presets.next()
            else:
                name = want
                if name in self.presets.names:
                    self.presets.history.append(name)
                    self.presets.at = len(self.presets.history) - 1
            if self._load(name, smooth):
                return
            if name is None:
                return
            want = "+"

    def _feed(self, dt: float):
        d, pm = library(), self.pm
        e = self.player.engine
        rate = getattr(self.player.state, "out_rate", 0) or 48000
        n = max(0, min(self._most, round(rate * dt)))     # it keeps only the last 576
        if n == 0:
            return
        got = e.scope(n) if e is not None and self.player.playing and not self.player.paused else None
        if got:
            buf = (c_float * len(got))(*got)
        else:
            buf = (c_float * (n * 2))()
        d.projectm_pcm_add_float(pm, buf, len(buf) // 2, 2)

    def paintGL(self):
        d = library()
        if self.pm is None and not self.error:
            self._start()
        if self.pm is None:
            f = self.context().functions()
            f.glClearColor(0, 0, 0, 1)
            f.glClear(0x4000)
            return
        now = time.perf_counter()
        dt, self._last = min(.25, max(0.0, now - self._last)), now
        dpr = self.devicePixelRatioF()
        w, h = max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr))
        if (w, h) != self._size:
            d.projectm_set_window_size(self.pm, w, h)
            self._size = (w, h)
        if self._switch and self._want is None:
            self._switch = False
            self._want, self._smooth = "+", True
        if self._want is not None:
            self._choose()
        self._feed(dt)
        fbo = self.defaultFramebufferObject()
        if not d.eg_pm_render(self.pm, fbo):
            name = self.presets.now()
            if name:
                self.presets.fail(name)
            self._want, self._smooth = "+", False
        self.frames += 1
        if self.guard_on:
            if self._guard is None:
                self._guard = FlashGuard(_get_proc)
            try:
                self._guard.paint(fbo, w, h)
            except Exception:
                self._guard.ok = False
            if not self._guard.ok:             # it's wanted and can't work here: no MilkDrop, rather than flashing undimmed
                f = self.context().functions()
                f.glBindFramebuffer(0x8D40, fbo)
                f.glClearColor(0, 0, 0, 1)
                f.glClear(0x4000)
                self._fail_all("Dimming flashing lights doesn't work with this graphics card, so MilkDrop stays off. It can be "
                               "shown without it: switch off Dim flashing lights in MilkDrop in Settings, Music.")
                QTimer.singleShot(0, self._release)
