"""Accessibility: the settings, what Windows asks for, colour vision, sound for one ear, caption style, choosing described
and SDH tracks, reading subtitles aloud, and using everything with the keyboard and a screen reader."""
from __future__ import annotations

import ctypes
import os
import queue
import re
import threading
from ctypes import POINTER, c_long, c_ulong, c_ushort, c_void_p, wintypes
from html import escape

from PySide6.QtCore import QEvent, QObject, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QAccessible, QAccessibleAnnouncementEvent, QKeySequence
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QAbstractSlider, QCheckBox, QComboBox, QDialog, QPushButton,
                               QSlider, QTabBar, QToolButton, QWidget)

DEFAULTS: dict[str, object] = {
    # seeing
    "size": "auto", "contrast": "auto", "motion": "auto", "colour": "off", "colour_strength": 100, "flash": False,
    # movement: "motion" is less motion ("on": nothing moves); how quick it is; whether the wheel glides
    "pace": "usual", "smooth": True,
    # hearing
    "mono": False, "balance": 0, "loud": "off", "subs_always": False, "sdh": False,
    # listening instead of looking
    "described": False, "speak": False, "speak_rate": 1, "speak_volume": 100, "speak_duck": True,
    # keys and time
    "single_keys": True, "skip": 10, "hide": "normal", "patience": "normal",
    # captions
    "sub_windows": False, "sub_font": "", "sub_bold": False, "sub_color": "#FFFFFF", "sub_opacity": 100, "sub_style": "outline",
    "sub_back": "#000000", "sub_back_opacity": 70, "sub_pos": 100, "sub_force": False, "sub_scale": 100,
}
SIZES = ("auto", "100", "115", "130", "150", "175", "200")
CAPTIONS = tuple(k for k in DEFAULTS if k.startswith("sub_"))
CAPTION_PRESETS: dict[str, dict] = {
    "standard": {},
    "box": {"sub_style": "box", "sub_back_opacity": 100, "sub_bold": True},
    "yellow": {"sub_style": "box", "sub_color": "#FFE34D", "sub_back_opacity": 100, "sub_bold": True},
    "large": {"sub_style": "box", "sub_back_opacity": 85, "sub_bold": True, "sub_scale": 160},
}
HIDE_AFTER = {"normal": 2.0, "5": 5.0, "10": 10.0, "always": 1e9}


# ------------------------------------------------------------------------------------------- what Windows asks for
class _HighContrast(ctypes.Structure):
    _fields_ = [("size", wintypes.UINT), ("flags", wintypes.DWORD), ("scheme", wintypes.LPWSTR)]


def windows_contrast() -> bool:
    hc = _HighContrast(size=ctypes.sizeof(_HighContrast))
    try:
        ctypes.windll.user32.SystemParametersInfoW(0x0042, hc.size, ctypes.byref(hc), 0)
    except OSError:
        return False
    return bool(hc.flags & 1)


def windows_less_motion() -> bool:
    on = wintypes.BOOL(True)
    try:
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)
    except OSError:
        return False
    return not on.value


def _registry(path: str) -> dict[str, object]:
    import winreg
    out: dict[str, object] = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
            i = 0
            while True:
                name, value, _ = winreg.EnumValue(k, i)
                out[name] = value
                i += 1
    except OSError:
        pass
    return out


def windows_text_scale() -> int:
    v = _registry(r"Software\Microsoft\Accessibility").get("TextScaleFactor", 100)
    return v if isinstance(v, int) and 100 <= v <= 225 else 100


def windows_captions() -> dict:
    """The caption style set in Windows (Settings, Accessibility, Captions), as our own settings."""
    r = _registry(r"Software\Microsoft\Windows\CurrentVersion\ClosedCaptioning")
    num = {k: v for k, v in r.items() if isinstance(v, int)}
    colors = {1: "#FFFFFF", 2: "#000000", 3: "#FF0000", 4: "#00FF00", 5: "#0000FF", 6: "#FFFF00", 7: "#FF00FF", 8: "#00FFFF"}
    parts = {1: 100, 2: 75, 3: 25, 4: 0}
    fonts = {1: "Courier New", 2: "Times New Roman", 3: "Consolas", 4: "Segoe UI", 5: "Comic Sans MS", 6: "Segoe Script", 7: "Segoe UI"}
    edges = {1: "none", 2: "shadow", 3: "shadow", 4: "outline", 5: "shadow"}
    back = parts.get(num.get("BackgroundOpacity", 0), 75)
    out = {"sub_color": colors.get(num.get("CaptionColor", 0), "#FFFFFF"),
           "sub_opacity": max(25, parts.get(num.get("CaptionOpacity", 0), 100)),
           "sub_font": fonts.get(num.get("CaptionFontStyle", 0), ""),
           "sub_back": colors.get(num.get("BackgroundColor", 0), "#000000"), "sub_back_opacity": back,
           "sub_scale": {1: 50, 2: 100, 3: 150, 4: 200}.get(num.get("CaptionSize", 0), 100)}
    out["sub_style"] = "box" if back else edges.get(num.get("CaptionEdgeEffect", 0), "outline")
    return out


# ------------------------------------------------------------------------------------------- the settings
class Access(QObject):
    changed = Signal(str)

    def __init__(self, qs: QSettings, parent=None):
        super().__init__(parent)
        self.qs = qs
        self._values: dict[str, object] = {k: qs.value(f"access/{k}", d, type=type(d)) for k, d in DEFAULTS.items()}
        if "access/sub_scale" not in qs.allKeys():  # the size used to be kept elsewhere
            self._values["sub_scale"] = int(round(qs.value("subs/scale", 1.0, type=float) * 100))
        self._windows = (windows_contrast(), windows_less_motion())
        self._apply_motion()

    def __getitem__(self, key: str):
        return self._values[key]

    def set(self, key: str, value):
        if self._values[key] == value:
            return
        self._values[key] = value
        self.qs.setValue(f"access/{key}", value)
        self._apply_motion()
        self.changed.emit(key)

    def use_captions(self, name: str):
        want = {**{k: DEFAULTS[k] for k in CAPTIONS}, **CAPTION_PRESETS[name]}
        for k, v in want.items():
            self._values[k] = v
            self.qs.setValue(f"access/{k}", v)
        self.changed.emit("sub_preset")

    @property
    def caption_preset(self) -> str:
        for name, p in CAPTION_PRESETS.items():
            if all(self._values[k] == p.get(k, DEFAULTS[k]) for k in CAPTIONS if k not in ("sub_force", "sub_pos")):
                return name
        return "own"

    def reset(self):
        for k, v in DEFAULTS.items():
            self._values[k] = v
            self.qs.remove(f"access/{k}")
        self.qs.remove("subs/scale")
        self._apply_motion()
        self.changed.emit("*")

    def follow_windows(self):
        """Windows' settings may have changed while the player was open."""
        now = (windows_contrast(), windows_less_motion())
        if now != self._windows:
            self._windows = now
            self._apply_motion()
            self.changed.emit("windows")

    @property
    def high_contrast(self) -> bool:
        return self["contrast"] == "on" or (self["contrast"] == "auto" and self._windows[0])

    @property
    def less_motion(self) -> bool:
        return self["motion"] == "on" or (self["motion"] == "auto" and self._windows[1])

    def _apply_motion(self):
        global _calm, _pace, _smooth
        _calm, _pace, _smooth = self.less_motion, str(self["pace"]), bool(self["smooth"])

    def captions(self) -> dict:
        c = {k: self._values[k] for k in CAPTIONS}
        if c["sub_windows"]:
            c.update(windows_captions())
        return c


_calm = False
_pace = "usual"
_smooth = True


def calm() -> bool:
    """Whether things should appear without moving."""
    return _calm


def pace() -> str:
    """How quick movements are: "slow", "usual" or "quick"."""
    return _pace


def smooth_scrolling() -> bool:
    """Whether the mouse wheel glides lists and pages (never with less motion)."""
    return _smooth and not _calm


def wanted_scale(qs: QSettings) -> float:
    """How much larger everything in the window is; read before the application starts."""
    size = str(qs.value("access/size", "auto"))
    pct = windows_text_scale() if size == "auto" else int(size) if size.isdigit() else 100
    return max(1.0, min(2.0, pct / 100))


def set_scale(qs: QSettings) -> float:
    scale = wanted_scale(qs)
    if scale > 1:
        os.environ["QT_SCALE_FACTOR"] = os.environ["EG_SCALE"] = f"{scale:g}"
    elif "EG_SCALE" in os.environ:  # inherited from before a restart
        os.environ.pop("QT_SCALE_FACTOR", None)
        os.environ.pop("EG_SCALE")
    return scale


# ------------------------------------------------------------------------------------------- picture
# how people with each kind of colour blindness see (Machado, Oliveira and Fernandes 2009, full strength, linear light)
_SEEN = {
    "protan": (0.152286, 1.052583, -0.204868, 0.114503, 0.786281, 0.099216, -0.003882, -0.048116, 1.051998),
    "deutan": (0.367322, 0.860646, -0.227968, 0.280085, 0.672501, 0.047413, -0.011820, 0.042940, 0.968881),
    "tritan": (1.255528, -0.076749, -0.178779, -0.078411, 0.930809, 0.147602, 0.004733, 0.691367, 0.303900),
}
# where the colours they can't tell apart go instead: daltonize.org's way for red; for the other two, what kept the most
# pairs of random lookalike colours apart without changing colours more than that
_MOVED = {
    "protan": (0.0, 0.0, 0.0, 0.7, 1.0, 0.0, 0.7, 0.0, 1.0),
    "deutan": (0.35, 0.0, 0.0, 0.35, 0.0, 0.0, -0.25, 0.0, 0.0),
    "tritan": (0.0, 0.0, -0.5, 0.0, 0.0, 0.55, 0.0, 0.0, 0.3),
}


def _apply3(m, c):
    return tuple(sum(m[3 * r + i] * c[i] for i in range(3)) for r in range(3))


def seen_as(kind: str, rgb: tuple[float, float, float]) -> tuple[float, ...]:
    """What someone with this colour blindness sees of a colour (0 … 1)."""
    lin = [max(0.0, min(1.0, x)) ** 2.2 for x in rgb]
    return tuple(max(0.0, min(1.0, x)) ** (1 / 2.2) for x in _apply3(_SEEN[kind], lin))


def shift_colour(kind: str, rgb: tuple[float, float, float], strength: float = 1.0) -> tuple[float, ...]:
    """The same as the shader below does."""
    lin = [max(0.0, min(1.0, x)) ** 2.2 for x in rgb]
    if kind == "grey":
        y = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
        out = [x + (y - x) * strength for x in lin]
    else:
        lost = [a - b for a, b in zip(lin, _apply3(_SEEN[kind], lin))]
        out = [x + strength * d for x, d in zip(lin, _apply3(_MOVED[kind], lost))]
    return tuple(max(0.0, min(1.0, x)) ** (1 / 2.2) for x in out)


def colour_shader(a: Access) -> str:
    kind = a["colour"]
    if kind not in _SEEN and kind != "grey":
        return ""

    def mat(m):  # GLSL wants columns
        return "mat3(" + ", ".join(f"{m[3 * r + c]:.6f}" for c in range(3) for r in range(3)) + ")"
    k = a["colour_strength"] / 100
    body = (f"float y = dot(l, vec3(0.2126, 0.7152, 0.0722)); l = mix(l, vec3(y), {k:.3f});" if kind == "grey" else
            f"l += {k:.3f} * ({mat(_MOVED[kind])} * (l - {mat(_SEEN[kind])} * l));")
    return ("//!HOOK OUTPUT\n//!BIND HOOKED\n//!DESC EG colour vision\n"
            "vec4 hook() { vec4 c = HOOKED_texOff(0); vec3 l = pow(clamp(c.rgb, 0.0, 1.0), vec3(2.2)); "
            f"{body} return vec4(pow(clamp(l, 0.0, 1.0), vec3(1.0 / 2.2)), c.a); }}\n")


# ------------------------------------------------------------------------------------------- sound
def audio_filter(a: Access, channels: int) -> list[str]:
    f: list[str] = []
    if a["loud"] != "off":
        soft = a["loud"] == "softer"
        f.append(f"acompressor=threshold={-30 if soft else -22}dB:ratio={14 if soft else 8}:attack=4:release=220:knee=5")
        f.append(f"alimiter=limit={0.25 if soft else 0.5}:attack=3:release=80:level=disabled")
    if a["mono"] and channels != 1:
        f.append("aformat=channel_layouts=stereo,pan=stereo|c0=0.5*c0+0.5*c1|c1=0.5*c0+0.5*c1")
    b = max(-100, min(100, int(a["balance"]))) / 100
    if b:
        left, right = min(1.0, 1.0 - b), min(1.0, 1.0 + b)
        if channels in (6, 8) and not a["mono"]:
            layout = "5.1" if channels == 6 else "7.1"
            f.append(f"aformat=channel_layouts={layout}")  # FL FR FC LFE BL BR (SL SR)
            f.append(f"pan={layout}|" + "|".join(
                f"c{i}={1.0 if i in (2, 3) else left if i % 2 == 0 else right:.3f}*c{i}" for i in range(channels)))
        else:
            f.append(f"aformat=channel_layouts=stereo,pan=stereo|c0={left:.3f}*c0|c1={right:.3f}*c1")
    return f


# ------------------------------------------------------------------------------------------- captions
def _argb(color: str, percent: int) -> str:
    return f"#{int(round(255 * max(0, min(100, percent)) / 100)):02X}{color.lstrip('#').upper()}"


def caption_props(c: dict) -> dict[str, str]:
    """mpv's properties for a caption style."""
    box, shadow, plain = c["sub_style"] == "box", c["sub_style"] == "shadow", c["sub_style"] == "none"
    light = c["sub_color"].upper() in ("#000000", "#0000FF")  # dark letters need a light edge
    return {
        "sub-font": c["sub_font"] or "sans-serif",
        "sub-bold": "yes" if c["sub_bold"] else "no",
        "sub-color": _argb(c["sub_color"], c["sub_opacity"]),
        "sub-outline-color": "#FFFFFFFF" if light else "#FF000000",
        "sub-border-style": "background-box" if box else "outline-and-shadow",
        "sub-back-color": _argb(c["sub_back"], c["sub_back_opacity"]) if box else "#A0000000",
        "sub-outline-size": "0" if box or plain else "1.2" if shadow else "1.8",
        "sub-shadow-offset": "4" if box else "2" if shadow else "0",
        "sub-pos": str(c["sub_pos"]),
        "sub-scale": f"{c['sub_scale'] / 100:.2f}",
        "sub-ass-override": "force" if c["sub_force"] else "scale",
    }


_DESCRIBED = re.compile(r"audio.?descri|descriptive|\bAD\b|described|visually impaired|audiodeskription|audiodescri", re.I)
_SDH = re.compile(r"\bSDH\b|\bCC\b|\bHoH\b|hard.of.hearing|hearing.impaired|deaf|closed caption", re.I)
_COMMENTARY = re.compile(r"commentary|director", re.I)


def described_track(tracks: list[dict]) -> dict | None:
    """The sound track that also says what happens on screen; in the language already playing if there's a choice."""
    now = next((t for t in tracks if t.get("selected")), {})
    hits = [t for t in tracks if t.get("visual-impaired") or (_DESCRIBED.search(t.get("title") or "")
                                                              and not _COMMENTARY.search(t.get("title") or ""))]
    return next((t for t in hits if t.get("lang") == now.get("lang")), hits[0] if hits else None)


def caption_track(tracks: list[dict], sdh: bool, lang: str = "") -> dict | None:
    """The subtitles to show: described ones for the deaf first if wanted, the current language first."""
    full = [t for t in tracks if not t.get("forced")] or tracks
    if not full:
        return None

    def rank(t):
        is_sdh = bool(t.get("hearing-impaired") or _SDH.search(t.get("title") or ""))
        return (bool(lang) and (t.get("lang") or "")[:2] != lang[:2], sdh and not is_sdh, not t.get("selected"), not t.get("default"))
    return sorted(full, key=rank)[0]


# ------------------------------------------------------------------------------------------- reading aloud
class _Guid(ctypes.Structure):
    _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]


def _guid(text: str) -> _Guid:
    g = _Guid()
    ctypes.oledll.ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(g))
    return g


class _Voice:
    """Windows' own speech (SAPI 5). Only used inside the speaker's thread."""

    SET_VOLUME, SET_RATE, SPEAK, WAIT = 30, 28, 20, 32

    def __init__(self):
        ctypes.oledll.ole32.CoInitializeEx(None, 2)
        self.p = c_void_p()
        ctypes.oledll.ole32.CoCreateInstance(
            ctypes.byref(_guid("{96749377-3391-11D2-9EE3-00C04F797396}")), None, 23,
            ctypes.byref(_guid("{6C44DF74-72B9-4992-A1EC-EF996E0422D4}")), ctypes.byref(self.p))
        self._table = ctypes.cast(ctypes.cast(self.p, POINTER(c_void_p))[0], POINTER(c_void_p))

    def _call(self, index, *types):
        return ctypes.WINFUNCTYPE(c_long, c_void_p, *types)(self._table[index])

    def set(self, rate: int, volume: int):
        self._call(self.SET_RATE, c_long)(self.p, max(-10, min(10, rate)))
        self._call(self.SET_VOLUME, c_ushort)(self.p, max(0, min(100, volume)))

    def speak(self, text: str, lang: str = ""):
        go = self._call(self.SPEAK, ctypes.c_wchar_p, wintypes.DWORD, POINTER(c_ulong))
        if lang and go(self.p, f'<voice required="Language={lang}">{escape(text)}</voice>', 1 | 2 | 8, None) >= 0:
            return
        go(self.p, text, 1 | 2 | 16, None)  # asynchronous, instead of what's being said, as plain text

    def quiet(self):
        self._call(self.SPEAK, ctypes.c_wchar_p, wintypes.DWORD, POINTER(c_ulong))(self.p, None, 1 | 2, None)

    def done(self, ms: int) -> bool:
        return self._call(self.WAIT, c_ulong)(self.p, ms) == 0

    def free(self):
        ctypes.WINFUNCTYPE(c_ulong, c_void_p)(self._table[2])(self.p)
        ctypes.windll.ole32.CoUninitialize()


_LANGS = {"en": "409", "de": "407", "fr": "40C", "es": "40A", "it": "410", "pt": "416", "nl": "413", "pl": "415", "ru": "419",
          "ja": "411", "ko": "412", "zh": "804", "sv": "41D", "da": "406", "nb": "414", "fi": "40B", "tr": "41F", "cs": "405",
          "el": "408", "hu": "40E"}
_THREE = {"eng": "en", "deu": "de", "ger": "de", "fra": "fr", "fre": "fr", "spa": "es", "ita": "it", "por": "pt", "nld": "nl", "dut": "nl",
          "pol": "pl", "rus": "ru", "jpn": "ja", "kor": "ko", "zho": "zh", "chi": "zh", "swe": "sv", "dan": "da", "nor": "nb", "fin": "fi",
          "tur": "tr", "ces": "cs", "cze": "cs", "ell": "el", "gre": "el", "hun": "hu"}


def spoken_text(text: str) -> str:
    """Without markup, speaker dashes and music notes."""
    t = re.sub(r"<[^>]*>|\{\\[^}]*\}", "", text or "")
    t = re.sub(r"[♪♫#]+", " ", t)
    t = re.sub(r"^\s*[-–—]\s*", "", t, flags=re.M)
    return re.sub(r"\s+", " ", t).strip()


class Speaker(QObject):
    speaking = Signal(bool)

    def __init__(self, parent=None, voice=_Voice):
        super().__init__(parent)
        self._make = voice
        self._jobs: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self.failed = False

    def say(self, text: str, lang: str = "", rate: int = 1, volume: int = 100):
        text = spoken_text(text)
        if not text or self.failed:
            return
        if self._thread is None:
            self._thread = threading.Thread(target=self._work, name="speech", daemon=True)
            self._thread.start()
        self._jobs.put((text, _LANGS.get(_THREE.get(lang.lower(), lang.lower()[:2]), ""), rate, volume))

    def stop(self):
        if self._thread is not None:
            self._jobs.put(("", "", 0, 0))

    def shutdown(self):
        if self._thread is not None:
            self._jobs.put(None)
            self._thread.join(1.0)
            self._thread = None

    def _tell(self, on: bool):
        try:
            self.speaking.emit(on)
        except RuntimeError:  # the player is gone
            pass

    def _work(self):  # thread
        try:
            v = self._make()
        except OSError:
            self.failed = True
            return
        busy = False
        try:
            while True:
                try:
                    job = self._jobs.get(timeout=None if not busy else 0.02)
                    while job is not None and not self._jobs.empty():  # only the latest line counts
                        job = self._jobs.get_nowait()
                    if job is None:
                        break
                    if job[0]:
                        v.set(job[2], job[3])
                        v.speak(job[0], job[1])
                        if not busy:
                            busy = True
                            self._tell(True)
                    else:
                        v.quiet()
                except queue.Empty:
                    pass
                if busy and v.done(60):
                    busy = False
                    self._tell(False)
            v.quiet()
        except OSError:  # Windows' speech broke off
            self.failed = True
            if busy:
                self._tell(False)
        finally:
            v.free()


# ------------------------------------------------------------------------------------------- screen reader and keyboard
def announce(widget: QWidget, text: str, now: bool = False):
    """Lets a screen reader say something."""
    if text and QAccessible.isActive():
        e = QAccessibleAnnouncementEvent(widget, text)
        e.setPoliteness(QAccessible.AnnouncementPoliteness.Assertive if now else QAccessible.AnnouncementPoliteness.Polite)
        QAccessible.updateAccessibility(e)


def _spoken_name(w: QWidget) -> str:
    text = w.text() if hasattr(w, "text") and callable(w.text) else ""
    if isinstance(text, str) and len(text) > 1 and not any(0xE000 <= ord(c) <= 0xF8FF for c in text):
        return ""  # its own text says it
    tip = (w.toolTip() or "").split("\n")[0]
    return re.split(r"\s+\(|\s+·", tip)[0].strip()  # without the shortcut


class _Keys(QObject):
    """A focused control gets its own keys before the player's shortcuts do."""

    BUTTON = (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Select)
    MOVES = (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End, Qt.Key_PageUp, Qt.Key_PageDown)

    def eventFilter(self, w, e):
        t = e.type()
        if t not in (QEvent.ShortcutOverride, QEvent.KeyPress):
            return False
        key, plain = e.key(), not e.modifiers() & (Qt.ControlModifier | Qt.AltModifier)
        if not plain:
            return False
        if t == QEvent.ShortcutOverride:
            mine = (key in self.BUTTON if isinstance(w, QAbstractButton) else
                    key in self.MOVES if isinstance(w, (QAbstractSlider, QTabBar)) else
                    key in self.MOVES + self.BUTTON if isinstance(w, (QComboBox, QAbstractItemView)) else False)
            if mine:
                e.accept()
                return True
            return False
        if isinstance(w, QAbstractButton) and key in (Qt.Key_Return, Qt.Key_Enter) and not e.isAutoRepeat():
            if isinstance(w, QPushButton) and isinstance(w.window(), QDialog):
                return False
            if isinstance(w, QToolButton) and w.menu() is not None:
                w.showMenu()
            else:
                w.click()
            return True
        if isinstance(w, QAbstractItemView) and key in self.BUTTON and not e.isAutoRepeat() and w.property("activates"):
            i = w.currentIndex()
            if i.isValid():
                w.itemClicked.emit(w.item(i.row()))
            return True
        return False


_keys: _Keys | None = None


def make_keyboard(root: QWidget):
    """Every control below can be reached with Tab and used with Space, Return and the arrows, and has a name."""
    global _keys
    if _keys is None:
        _keys = _Keys()
    for w in [root, *root.findChildren(QWidget)]:
        if not isinstance(w, (QAbstractButton, QSlider, QComboBox, QTabBar, QAbstractItemView)) or w.property("keyboardReady"):
            continue
        if isinstance(w, QToolButton) and w.parentWidget() is not None and w.parentWidget().inherits("QTabBar"):
            continue
        w.setProperty("keyboardReady", True)
        if w.focusPolicy() == Qt.NoFocus:
            w.setFocusPolicy(Qt.TabFocus)  # by keyboard only: a click doesn't take the keys away from the player
        if not w.accessibleName() and isinstance(w, (QAbstractButton, QComboBox)) and not isinstance(w, QCheckBox):
            name = _spoken_name(w)
            if name:
                w.setAccessibleName(name)
        w.installEventFilter(_keys)


def is_single_key(seq: QKeySequence) -> bool:
    """A letter, digit or sign alone (or with Shift), which speech software and shaky hands press by accident."""
    if seq.count() != 1:
        return False
    k = seq[0]
    if k.keyboardModifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
        return False
    return 0x21 <= int(k.key().value) <= 0xFF


class SingleKeys:
    """Takes the one-letter shortcuts away and gives them back."""

    def __init__(self):
        self._taken: list[tuple[object, list[QKeySequence]]] = []

    def set(self, actions, allowed: bool):
        if allowed:
            for a, keys in self._taken:
                a.setShortcuts(keys)
            self._taken = []
        elif not self._taken:
            for a in actions:
                keys = a.shortcuts()
                if any(is_single_key(k) for k in keys):
                    self._taken.append((a, keys))
                    a.setShortcuts([k for k in keys if not is_single_key(k)])


class Watcher(QObject):
    """Looks now and then whether Windows' own settings have changed."""

    def __init__(self, a: Access, parent=None):
        super().__init__(parent)
        self._timer = QTimer(self, interval=3000, timeout=a.follow_windows)
        self._timer.start()
