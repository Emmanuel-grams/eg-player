"""The engineer's view of the enhancements (Ctrl+Shift+R): every processor with its real settings and units, curves to drag, how much
each one takes away and how late it is, only what one changes, undo, chains saved and shared. Each curve is drawn from its formulas and,
beside it, measured from the engine's own processor: the dots are what really comes out of it."""
from __future__ import annotations

import math
import os
import threading
import time
from collections import deque

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QAbstractSpinBox, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QInputDialog, QLabel, QListWidget, QListWidgetItem, QMenu, QPushButton, QScrollArea, QSizePolicy, QSplitter, QStyle,
                               QStyledItemDelegate, QToolButton, QVBoxLayout, QWidget)

from .. import access, paths, theme
from . import engine as en
from . import enhance as fx
from .fxpanel import switch
from .ui import elide, font

KEY = Qt.UserRole
HZ = [20 * 1000 ** (i / 239) for i in range(240)]     # where the curves are drawn, 20 Hz to 20 kHz
SEEN = HZ[::3]                                          # ...and where they're measured
GAIN_KINDS = (fx.PK, fx.LS, fx.HS)
HEADLINE = ("proc-parametric-equalizer", "proc-compressor", "proc-limiter", "proc-gate-and-expander", "proc-dynamic-band", "proc-multiband-compressor",
            "proc-saturation")
COLORS = ("#ff7a3d", "#3d8bff", "#4cc38a", "#e0b341", "#c86bfa", "#ff5c8a", "#5ad1e0", "#a0e05a", "#e08a5a", "#8a9cff")
SUFFIX = {"%": " %", "dB": " dB", "Hz": " Hz", "ms": " ms", "s": " s", ":1": " : 1", "x": " ×", "bits": " bits", "st": " st", "°": "°", "µs": " µs",
          "/s": " a second"}
MEASURED = "Line: from the formulas.  Dots: measured in the engine"


def clamp(x: float, a: float, b: float) -> float:
    return a if x < a else b if x > b else x


def db(v: float) -> float:
    return 20 * math.log10(max(v, 1e-30))


# ---------------------------------------------------------------------- the formulas
def _less(x: float, thr: float, ratio: float, knee: float) -> float:
    """How much less, in dB: the engine's own soft knee."""
    d = x - thr
    if 2 * d < -knee:
        return 0.0
    if knee > 0 and 2 * abs(d) <= knee:
        t = d + knee / 2
        return (1 / ratio - 1) * t * t / (2 * knee)
    return (1 / ratio - 1) * d


def transfer(kind: int, p: list[float], x: float) -> float:
    """What comes out (its peak, dBFS) of a steady tone that goes in at `x` (its peak, dBFS), by the formulas. `p`: as the processor gets it."""
    if kind == fx.PCOMP_:
        det = x - (3.0103 if p[8] > .5 else 0)          # the RMS of a tone is 3 dB below its peak
        t = -_less(det, p[0], max(1.0, p[1]), max(0.0, p[2]))
        if p[12] > 0:
            t = min(t, p[12])
        return x + db(1 - p[6] + p[6] * 10 ** ((p[5] - t) / 20))
    if kind == fx.COMP_:
        det = x + (db(.70710678 * 1.2) if p[8] > 0 else 0)
        g = _less(det, p[0], p[1], p[2])
        if p[10] > 0 and det < p[0]:
            g += min(p[10], (p[0] - det) * (1 - 1 / p[1])) * clamp((det + 70) / 15, 0, 1)
        return x + db(1 - p[6] + p[6] * 10 ** ((g + p[5]) / 20))
    if kind == fx.GATE_:
        d = p[0] - x
        return x + (-min(-p[5], d * (p[1] - 1)) if d > 0 else 0)
    if kind in (fx.PLIMIT_, fx.LIMIT_):
        a = 10 ** ((x + p[0]) / 20)
        if kind == fx.LIMIT_ and p[3] > 0:
            t = 10 ** (p[1] / 20) * 1.4
            a += (t * math.tanh(a / t) - a) * p[3]
        return min(db(a), p[1])
    return x


def eq_params(bands, gain: float = 0.0) -> list[float]:
    """Bands of (kind, Hz, dB, Q, sections) as the equalizer for engineers takes them."""
    p = [0.0, gain]
    for b in bands[:fx.LPB]:
        p += [float(b[0]), b[1], b[2], b[3], float(b[4])]
    return p + [-1, 1000, 0, 1, 1] * (fx.LPB - min(fx.LPB, len(bands)))


# ---------------------------------------------------------------------- drawing
def log_x(r: QRectF, f: float) -> float:
    return r.left() + r.width() * math.log(max(f, 1e-9) / 20) / math.log(1000)


def freq_at(r: QRectF, x: float) -> float:
    return 20 * 1000 ** ((x - r.left()) / max(1.0, r.width()))


def lin_y(r: QRectF, v: float, lo: float, hi: float) -> float:
    return r.bottom() - r.height() * (v - lo) / (hi - lo)


def value_at(r: QRectF, y: float, lo: float, hi: float) -> float:
    return lo + (r.bottom() - y) / max(1.0, r.height()) * (hi - lo)


def freq_grid(p: QPainter, r: QRectF, lo: float, hi: float, step: float):
    p.fillRect(r, QColor(theme.BG))
    p.setFont(font(10, mono=True))
    for f in (20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000):
        x = log_x(r, f)
        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
        p.setPen(QColor(theme.TEXT_DIM))
        p.drawText(QRectF(x - 30, r.bottom() + 4, 60, 16), int(Qt.AlignHCenter | Qt.AlignTop), f"{f // 1000}k" if f >= 1000 else str(f))
    level_grid(p, r, lo, hi, step)


def level_grid(p: QPainter, r: QRectF, lo: float, hi: float, step: float, vertical: bool = False):
    p.setFont(font(10, mono=True))
    v = math.ceil(lo / step) * step
    while v <= hi + 1e-9:
        y = lin_y(r, v, lo, hi)
        p.setPen(QPen(QColor(theme.GRID if v == 0 else theme.BORDER), 1))
        p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
        p.setPen(QColor(theme.TEXT_DIM))
        p.drawText(QRectF(r.left() - 44, y - 8, 40, 16), int(Qt.AlignRight | Qt.AlignVCenter), f"{v:+.0f}" if v else "0")
        if vertical:
            x = r.left() + r.width() * (v - lo) / (hi - lo)
            p.setPen(QPen(QColor(theme.GRID if v == 0 else theme.BORDER), 1))
            p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(QRectF(x - 20, r.bottom() + 4, 40, 16), int(Qt.AlignHCenter | Qt.AlignTop), f"{v:+.0f}" if v else "0")
        v += step


def curve_path(r: QRectF, ys, lo: float, hi: float, xs=HZ) -> QPainterPath:
    path = QPainterPath()
    for i, (f, y) in enumerate(zip(xs, ys)):
        pt = QPointF(log_x(r, f), lin_y(r, clamp(y, lo - 2, hi + 2), lo, hi))
        path.moveTo(pt) if i == 0 else path.lineTo(pt)
    return path


def fill_path(r: QRectF, ys, lo: float, hi: float) -> QPainterPath:
    path = curve_path(r, ys, lo, hi)
    zero = lin_y(r, clamp(0, lo, hi), lo, hi)
    path.lineTo(r.right(), zero)
    path.lineTo(r.left(), zero)
    path.closeSubpath()
    return path


def handle(p: QPainter, pt: QPointF, color: str, on: bool, text: str = ""):
    p.setPen(QPen(QColor(theme.pick("#ffffff", theme.TEXT) if on else theme.BG), 2 if on else 1.5))
    p.setBrush(QColor(color))
    p.drawEllipse(pt, 8, 8)
    if text:
        p.setPen(QColor("#111114"))
        p.setFont(font(10, QFont.Bold))
        p.drawText(QRectF(pt.x() - 8, pt.y() - 8, 16, 16), Qt.AlignCenter, text)


def notice(p: QPainter, r: QRectF, text: str):
    p.setFont(font(10.5))
    p.setPen(QColor(theme.TEXT_DIM))
    p.drawText(r.adjusted(8, 4, -8, 0), int(Qt.AlignLeft | Qt.AlignTop), text)


# ---------------------------------------------------------------------- settings as numbers
def decimals(s: fx.Slider) -> int:
    span = s.high - s.low
    if s.whole:
        return 0
    if 0 < s.low < .01:
        return 3
    if 0 < s.low < 1 or span <= 3:
        return 2
    if s.unit == "%":
        return 1 if span < 100 else 0
    if s.unit == "Hz":
        return 1 if s.low < 100 else 0
    return 1 if span <= 100 else 0


class Num(QDoubleSpinBox):
    """One setting as a number in its unit. The wheel only turns it when it has the keys, so the page can scroll."""

    def __init__(self, s: fx.Slider):
        super().__init__()
        self.s = s
        self.setDecimals(decimals(s))
        self.setRange(s.low, s.high)
        if s.unit == "Q":
            self.setPrefix("Q ")
        self.setSuffix(SUFFIX.get(s.unit, ""))
        if s.off and not s.off_high:
            self.setSpecialValueText(s.off)
        if s.log or s.unit == "Hz":
            self.setStepType(QAbstractSpinBox.AdaptiveDecimalStepType)
        else:
            self.setSingleStep(max(10 ** -self.decimals(), 10 ** math.floor(math.log10(max(s.high - s.low, 1e-9) / 100))))
        self.setKeyboardTracking(False)
        self.setAccelerated(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(s.name)
        tip = f"{s.name}: {s.text(s.low)} to {s.text(s.high)}, as it comes {s.text(s.default)}"
        if s.off:
            tip += f". At its {'highest' if s.off_high else 'lowest'}: {s.off}"
        self.setToolTip(tip)
        self.setMinimumWidth(118)

    def put(self, v: float):
        self.blockSignals(True)
        self.setValue(v)
        self.blockSignals(False)

    def wheelEvent(self, e):
        if self.hasFocus():
            super().wheelEvent(e)
        else:
            e.ignore()


class Pick(QComboBox):
    def __init__(self, s: fx.Slider):
        super().__init__()
        self.s = s
        self.addItems(list(s.choices))
        self.setAccessibleName(s.name)
        self.setFocusPolicy(Qt.StrongFocus)

    def put(self, v: float):
        self.blockSignals(True)
        self.setCurrentIndex(int(clamp(round(v), 0, self.count() - 1)))
        self.blockSignals(False)

    def wheelEvent(self, e):
        if self.hasFocus():
            super().wheelEvent(e)
        else:
            e.ignore()


# ---------------------------------------------------------------------- the equalizer's curve
class EqView(QWidget):
    """The parametric equalizer: its curve, each band in its colour, the bands to drag. Drag a band to move it; the wheel over one,
    or Page up and down, changes its Q; a double click adds a band, or takes one away; the right button chooses its kind.
    With the keys: 1 to 0 choose a band, the arrows move it (Shift: further), Delete takes it away, Insert adds one."""

    def __init__(self, win, key: str):
        super().__init__()
        self.win, self.key = win, key
        self.sel = -1
        self.drag = -1
        self.pending: dict[int, float] = {}
        self.top = 24
        self._cache = None
        self._flush = QTimer(self, singleShot=True, timeout=self.flush)
        self.setMinimumHeight(300)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setAccessibleName("Equalizer curve")
        self.setAccessibleDescription(self.__doc__.split("\n")[0])
        self.setToolTip("Drag a band to move it, the wheel over it for its Q, a double click to add or take away a band, the right button for its kind.\n"
                        "Keys: 1 to 0 choose a band, the arrows move it (Shift: further), Page up and down its Q, Delete, Insert.")

    def area(self) -> QRectF:
        return QRectF(self.rect()).adjusted(48, 26, -14, -24)

    def values(self) -> list[float]:
        x = self.win.fx.get(self.key)
        v = list(x.values) if x is not None else fx.find(self.key).defaults()
        for i, val in self.pending.items():
            v[i] = val
        return v

    def linear(self) -> bool:
        return self.values()[fx.LPB * 5 + 1] >= .5

    @staticmethod
    def bands(v) -> list[tuple]:
        out = []
        for b in range(fx.LPB):
            k, f, g, q, sl = v[b * 5:b * 5 + 5]
            code = fx.EQ_CODES[int(clamp(round(k), 0, len(fx.EQ_CODES) - 1))]
            if code >= 0:
                out.append((b, code, f, g, q, int(round(sl)) + 1 if code in (fx.LP, fx.HP) else 1))
        return out

    def curves(self, v):
        """(the whole curve, each band's, where each band's point is), from the formulas."""
        rate = self.win.rate()
        key = (tuple(v), rate)
        if self._cache is not None and self._cache[0] == key:
            return self._cache[1]
        bands = self.bands(v)
        total = en.eq_curve(eq_params([b[1:] for b in bands], v[fx.LPB * 5]), HZ, rate)
        each = {b[0]: en.eq_curve(eq_params([b[1:]]), HZ, rate) for b in bands}
        at = {b[0]: (en.eq_curve(eq_params([b[1:]]), [b[2]], rate) or [0.0])[0] for b in bands}
        got = (total, each, at)
        self._cache = (key, got)
        return got

    def point(self, r: QRectF, b: tuple, at: dict) -> QPointF:
        y = b[3] if b[1] in GAIN_KINDS else at.get(b[0], 0.0)
        return QPointF(clamp(log_x(r, b[2]), r.left(), r.right()), lin_y(r, clamp(y, -self.top, self.top), -self.top, self.top))

    def band_at(self, pos: QPointF) -> int:
        v = self.values()
        total, _each, at = self.curves(v)
        if total is None:
            return -1
        r, best, far = self.area(), -1, 13.0
        for b in self.bands(v):
            pt = self.point(r, b, at)
            d = math.hypot(pos.x() - pt.x(), pos.y() - pt.y())
            if d < far:
                best, far = b[0], d
        return best

    def describe(self, b: int) -> str:
        return self.describe_values(self.values(), b, True)

    @staticmethod
    def describe_values(v, b: int, number: bool = False) -> str:
        sl = fx.find("proc-parametric-equalizer").sliders
        k, f, g, q, slope = v[b * 5:b * 5 + 5]
        code = fx.EQ_CODES[int(clamp(round(k), 0, len(fx.EQ_CODES) - 1))]
        if code < 0:
            return f"Band {b + 1}: off"
        bits = ([f"Band {b + 1}"] if number else []) + [fx.EQ_KINDS[int(round(k))].lower(), sl[b * 5 + 1].text(f)]
        if code in GAIN_KINDS:
            bits.append(sl[b * 5 + 2].text(g))
        if code in (fx.LP, fx.HP):
            bits.append(fx.SLOPES[int(round(slope))])
        if code not in (fx.LP, fx.HP) or int(round(slope)) == 0:
            bits.append(f"Q {q:.2f}")
        return ", ".join(bits)

    # ---- changing
    def change(self, ch: dict[int, float], now: bool = False):
        self.pending.update(ch)
        self.update()
        if now:
            self.flush()
        elif not self._flush.isActive():
            self._flush.start(160 if self.linear() else 30)    # a linear one is made anew each time

    def flush(self):
        self._flush.stop()
        if self.pending:
            ch, self.pending = self.pending, {}
            self.win.fx.set_values(self.key, ch)

    def add_band(self, f: float, g: float):
        v = self.values()
        free = next((b for b in range(fx.LPB) if int(round(v[b * 5])) == 0), -1)
        if free < 0:
            self.win.note("All ten bands are in use.")
            return
        self.sel = free
        self.change({free * 5: 1.0, free * 5 + 1: round(clamp(f, 2, 24000), 1), free * 5 + 2: round(clamp(g, -30, 30), 1), free * 5 + 3: 1.0, free * 5 + 4: 0.0}, True)
        access.announce(self, self.describe(free))

    def set_kind(self, b: int, k: int):
        self.change({b * 5: float(k)}, True)

    # ---- the mouse and the keys
    def mousePressEvent(self, e):
        self.setFocus(Qt.MouseFocusReason)
        b = self.band_at(e.position())
        if e.button() == Qt.LeftButton:
            if b >= 0:
                self.sel = self.drag = b
                access.announce(self, self.describe(b))
            self.update()
        elif e.button() == Qt.RightButton and b >= 0:
            self.sel = b
            self.update()
            self.menu(b, e.globalPosition().toPoint())

    def menu(self, b: int, at):
        v = self.values()
        m = QMenu(self)
        now = int(round(v[b * 5]))
        for k, name in enumerate(fx.EQ_KINDS):
            a = m.addAction(name)
            a.setCheckable(True)
            a.setChecked(k == now)
            a.triggered.connect(lambda _=False, k=k: self.set_kind(b, k))
        if fx.EQ_CODES[now] in (fx.LP, fx.HP):
            s = m.addMenu("Slope")
            for k, name in enumerate(fx.SLOPES):
                a = s.addAction(name)
                a.setCheckable(True)
                a.setChecked(k == int(round(v[b * 5 + 4])))
                a.triggered.connect(lambda _=False, k=k: self.change({b * 5 + 4: float(k)}, True))
        m.exec(at)

    def mouseMoveEvent(self, e):
        if self.drag < 0:
            self.setCursor(Qt.PointingHandCursor if self.band_at(e.position()) >= 0 else Qt.CrossCursor)
            return
        r, b, v = self.area(), self.drag, self.values()
        code = fx.EQ_CODES[int(round(v[b * 5]))]
        ch = {b * 5 + 1: round(clamp(freq_at(r, e.position().x()), 2, 24000), 1)}
        if code in GAIN_KINDS:
            ch[b * 5 + 2] = round(clamp(value_at(r, e.position().y(), -self.top, self.top), -30, 30), 2)
        self.change(ch)

    def mouseReleaseEvent(self, e):
        if self.drag >= 0:
            self.drag = -1
            self.flush()

    def mouseDoubleClickEvent(self, e):
        b = self.band_at(e.position())
        if b >= 0:
            self.drag = -1
            self.set_kind(b, 0)
            self.sel = -1
            access.announce(self, f"Band {b + 1} off")
        else:
            r = self.area()
            self.add_band(freq_at(r, e.position().x()), value_at(r, e.position().y(), -self.top, self.top))

    def wheelEvent(self, e):
        b = self.band_at(e.position())
        if b < 0:
            e.ignore()
            return
        q = self.values()[b * 5 + 3] * 1.12 ** (e.angleDelta().y() / 120)
        self.sel = b
        self.change({b * 5 + 3: round(clamp(q, .1, 30), 3)})
        e.accept()

    def keyPressEvent(self, e):
        k, far = e.key(), bool(e.modifiers() & Qt.ShiftModifier)
        if Qt.Key_0 <= k <= Qt.Key_9:
            self.sel = (k - Qt.Key_0 - 1) % 10
            self.update()
            access.announce(self, self.describe(self.sel))
            return
        if k in (Qt.Key_Insert, Qt.Key_Plus):
            self.add_band(1000, 0)
            return
        v = self.values()
        b = self.sel
        if b < 0 or int(round(v[b * 5])) == 0:
            used = [x[0] for x in self.bands(v)]
            if k in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down, Qt.Key_PageUp, Qt.Key_PageDown, Qt.Key_Delete) and used:
                b = self.sel = used[0]
            else:
                super().keyPressEvent(e)
                return
        code = fx.EQ_CODES[int(round(v[b * 5]))]
        if k in (Qt.Key_Left, Qt.Key_Right):
            self.change({b * 5 + 1: round(clamp(v[b * 5 + 1] * 2 ** ((1 if k == Qt.Key_Right else -1) * (1 / 3 if far else 1 / 24)), 2, 24000), 1)})
        elif k in (Qt.Key_Up, Qt.Key_Down) and code in GAIN_KINDS:
            self.change({b * 5 + 2: round(clamp(v[b * 5 + 2] + (1 if k == Qt.Key_Up else -1) * (3 if far else .5), -30, 30), 2)})
        elif k in (Qt.Key_PageUp, Qt.Key_PageDown):
            self.change({b * 5 + 3: round(clamp(v[b * 5 + 3] * 1.25 ** (1 if k == Qt.Key_PageUp else -1), .1, 30), 3)})
        elif k in (Qt.Key_Delete, Qt.Key_Backspace):
            self.set_kind(b, 0)
            self.sel = -1
            access.announce(self, f"Band {b + 1} off")
            return
        else:
            super().keyPressEvent(e)
            return
        access.announce(self, self.describe(b))

    def focusOutEvent(self, e):
        self.flush()
        super().focusOutEvent(e)

    # ---- drawing
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        v = self.values()
        if self.drag < 0:
            big = max([abs(b[3]) for b in self.bands(v) if b[1] in GAIN_KINDS] + [abs(v[fx.LPB * 5])] + [0])
            self.top = 12 if big <= 10 else 24 if big <= 22 else 30
        lo, hi, r = -self.top, self.top, self.area()
        freq_grid(p, r, lo, hi, 6 if self.top > 12 else 3)
        total, each, at = self.curves(v)
        if total is None:
            notice(p, r, "The sound engine isn't there, so the curve can't be drawn.")
            return
        p.save()
        p.setClipRect(r)
        for b, ys in each.items():
            c = QColor(COLORS[b])
            c.setAlpha(70 if b == self.sel else 34)
            p.fillPath(fill_path(r, ys, lo, hi), c)
        p.setPen(QPen(QColor(theme.ACCENT), 2.2))
        p.setBrush(Qt.NoBrush)
        p.drawPath(curve_path(r, total, lo, hi))
        m = self.win.measured_for(self.key, v)
        diff = None
        if m is not None:
            hz, got, _late = m
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.ACCENT_2))
            for f, y in zip(hz, got):
                if lo - 1 <= y <= hi + 1:
                    p.drawEllipse(QPointF(log_x(r, f), lin_y(r, y, lo, hi)), 2.3, 2.3)
            near = [abs(a - b) for a, b in zip(total[::3], got) if a > -60]
            diff = max(near) if near else None
        p.restore()
        for b in self.bands(v):
            handle(p, self.point(r, b, at), COLORS[b[0]], b[0] == self.sel or b[0] == self.drag, str((b[0] + 1) % 10))
        p.setFont(font(10.5))
        p.setPen(QColor(theme.TEXT_DIM))
        bits = MEASURED + (f", within {diff:.3f} dB above −60 dB" if diff is not None else " when it's still")
        p.drawText(QRectF(r.left(), 4, r.width(), 18), int(Qt.AlignLeft | Qt.AlignVCenter), elide(bits, font(10.5), r.width() * (.55 if self.sel >= 0 else 1)))
        if 0 <= self.sel < fx.LPB:
            p.setPen(QColor(COLORS[self.sel]))
            p.drawText(QRectF(r.left(), 4, r.width(), 18), int(Qt.AlignRight | Qt.AlignVCenter), self.describe(self.sel))
        if self.hasFocus():
            p.setPen(QPen(QColor(theme.ACCENT), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5))


# ---------------------------------------------------------------------- compressor, gate, limiter
class DynView(QWidget):
    """How loud it comes out for how loud it goes in: the line from the formulas, the dots measured from the processor with a steady
    tone, the moving dot where the music is now; beside it how much it takes away, now and over the last six seconds.
    Drag the threshold point sideways, the end of the line up and down for the ratio (a limiter: its corner, for drive and ceiling)."""

    def __init__(self, win, key: str, view: str):
        super().__init__()
        self.win, self.key, self.view = win, key, view
        self.lo = -90 if view == "gate" else -60
        self.hist: deque = deque([0.0] * 180, maxlen=180)
        self.trail: deque = deque(maxlen=24)
        self.drag = ""
        self.setFixedHeight(400)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setAccessibleName({"comp": "Compressor curve", "gate": "Gate curve", "limit": "Limiter curve"}[view])
        self.setAccessibleDescription("Arrows left and right: threshold" + (", up and down: ratio" if view == "comp" else "") if view != "limit"
                                      else "Arrows up and down: ceiling, left and right: drive")
        self.setToolTip("Drag the points on the line. " + self.accessibleDescription() + " (Shift: finer).")

    def part(self):
        x = self.win.fx.get(self.key)
        try:
            parts = x.e.rack(x.values) if x is not None else []
        except (ArithmeticError, ValueError):
            parts = []
        return parts[0] if parts else None

    def areas(self) -> tuple[QRectF, QRectF, QRectF]:
        r = QRectF(self.rect())
        side = max(120.0, min(r.height() - 48, r.width() * .44))
        tr = QRectF(r.left() + 46, r.top() + 26, side, side)
        bar = QRectF(tr.right() + 16, tr.top(), 12, side)
        hr = QRectF(bar.right() + 50, tr.top(), max(60.0, r.right() - 14 - bar.right() - 50), side)
        return tr, bar, hr

    def depth(self, p) -> float:
        return clamp(abs(p[5]), 24, 90) if self.view == "gate" and p is not None else 24.0

    def xy(self, tr: QRectF, x: float, y: float) -> QPointF:
        return QPointF(tr.left() + tr.width() * (x - self.lo) / (6 - self.lo), lin_y(tr, clamp(y, self.lo - 1, 7), self.lo, 6))

    def back(self, tr: QRectF, pos: QPointF) -> tuple[float, float]:
        return self.lo + (pos.x() - tr.left()) / max(1.0, tr.width()) * (6 - self.lo), value_at(tr, pos.y(), self.lo, 6)

    def handles(self, tr: QRectF) -> list[tuple[str, QPointF]]:
        part = self.part()
        if part is None:
            return []
        kind, p = part
        if self.view == "limit":
            return [("corner", self.xy(tr, p[1] - p[0], p[1]))]
        out = [("thr", self.xy(tr, p[0], transfer(kind, p, p[0])))]
        if self.view == "comp":
            out.append(("ratio", self.xy(tr, 0, transfer(kind, p, 0))))
        return out

    def feed(self, now: dict | None):
        g = min(now["gr"][0], 0.0) if now else 0.0
        self.hist.append(g)
        if now and now["pin"] > 1e-4:
            self.trail.append((db(now["pin"]), db(now["pout"]), time.monotonic()))
        self.update()

    # ---- the mouse and the keys
    def mousePressEvent(self, e):
        self.setFocus(Qt.MouseFocusReason)
        tr = self.areas()[0]
        for name, pt in self.handles(tr):
            if math.hypot(e.position().x() - pt.x(), e.position().y() - pt.y()) < 13:
                self.drag = name
                return

    def mouseMoveEvent(self, e):
        tr = self.areas()[0]
        if not self.drag:
            near = any(math.hypot(e.position().x() - pt.x(), e.position().y() - pt.y()) < 13 for _n, pt in self.handles(tr))
            self.setCursor(Qt.PointingHandCursor if near else Qt.ArrowCursor)
            return
        x, y = self.back(tr, e.position())
        self.move_to(self.drag, x, y)

    def move_to(self, name: str, x: float, y: float):
        part = self.part()
        if part is None:
            return
        kind, p = part
        f = self.win.fx
        if name == "thr":
            f.set_values(self.key, {0: round(x, 1)})
        elif name == "ratio" and p[0] < 0:
            room = y - p[5] - p[0]
            f.set_values(self.key, {1: round(-p[0] / room, 2) if room > 1e-3 else 100.0})
        elif name == "corner":
            ceiling = round(clamp(y, -24, 0), 2)
            f.set_values(self.key, {1: ceiling, 0: round(ceiling - x, 1)})

    def mouseReleaseEvent(self, e):
        self.drag = ""

    def keyPressEvent(self, e):
        part = self.part()
        if part is None:
            return super().keyPressEvent(e)
        kind, p = part
        k, fine = e.key(), bool(e.modifiers() & Qt.ShiftModifier)
        x = self.win.fx.get(self.key)
        sl = x.e.sliders
        if self.view == "limit" and k in (Qt.Key_Up, Qt.Key_Down):
            i, by = 1, (.1 if fine else .5) * (1 if k == Qt.Key_Up else -1)
        elif self.view == "limit" and k in (Qt.Key_Left, Qt.Key_Right):
            i, by = 0, (.1 if fine else .5) * (1 if k == Qt.Key_Right else -1)
        elif k in (Qt.Key_Left, Qt.Key_Right):
            i, by = 0, (.1 if fine else 1) * (1 if k == Qt.Key_Right else -1)
        elif self.view == "comp" and k in (Qt.Key_Up, Qt.Key_Down):
            i = 1
            self.win.fx.set_values(self.key, {1: round(x.values[1] * (1.02 if fine else 1.12) ** (1 if k == Qt.Key_Up else -1), 2)})
            access.announce(self, f"{sl[1].name} {sl[1].text(self.win.fx.get(self.key).values[1])}")
            return
        else:
            return super().keyPressEvent(e)
        self.win.fx.set_values(self.key, {i: round(x.values[i] + by, 2)})
        access.announce(self, f"{sl[i].name} {sl[i].text(self.win.fx.get(self.key).values[i])}")

    # ---- drawing
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        tr, bar, hr = self.areas()
        part = self.part()
        step = 10 if self.view == "gate" else 6
        p.fillRect(tr, QColor(theme.BG))
        level_grid(p, tr, self.lo, 6, step, vertical=True)
        p.setPen(QPen(QColor(theme.GRID), 1, Qt.DashLine))
        p.drawLine(self.xy(tr, self.lo, self.lo), self.xy(tr, 6, 6))
        if part is not None:
            kind, pr = part
            p.save()
            p.setClipRect(tr)
            path = QPainterPath()
            n = int((6 - self.lo) * 4)
            for i in range(n + 1):
                x = self.lo + i / 4
                pt = self.xy(tr, x, transfer(kind, pr, x))
                path.moveTo(pt) if i == 0 else path.lineTo(pt)
            p.setPen(QPen(QColor(theme.ACCENT), 2.2))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
            x = self.win.fx.get(self.key)
            m = self.win.measured_for(self.key, x.values) if x is not None else None
            if m is not None:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(theme.ACCENT_2))
                for a, b in zip(*m):
                    p.drawEllipse(self.xy(tr, a, b), 3, 3)
            t = time.monotonic()
            for a, b, when in self.trail:
                age = t - when
                if age < 1.2:
                    c = QColor(theme.pick("#ffffff", theme.TEXT))
                    c.setAlpha(int(230 * (1 - age / 1.2)))
                    p.setBrush(c)
                    p.setPen(Qt.NoPen)
                    p.drawEllipse(self.xy(tr, a, b), 4 if age < .05 else 2.5, 4 if age < .05 else 2.5)
            p.restore()
            for name, pt in self.handles(tr):
                handle(p, pt, theme.ACCENT, name == self.drag)
        p.setFont(font(10.5))
        p.setPen(QColor(theme.TEXT_DIM))
        p.drawText(QRectF(tr.left(), 4, tr.width() + 400, 18), int(Qt.AlignLeft | Qt.AlignVCenter),
                   MEASURED + f" with a 1 kHz tone.  {'White' if theme.dark() else 'Black'}: the music now.  Across: in, up: out, dBFS")
        p.setFont(font(10.5))
        # how much it takes away
        deep = self.depth(part[1] if part else None)
        now = self.hist[-1]
        most = min(list(self.hist)[-60:]) if self.hist else 0.0
        p.fillRect(bar, QColor(theme.pick("#2a2a30", "#e2e2e7")))
        h = bar.height() * min(1.0, -now / deep)
        p.fillRect(QRectF(bar.left(), bar.top(), bar.width(), h), QColor(theme.ACCENT))
        y = bar.top() + bar.height() * min(1.0, -most / deep)
        p.setPen(QPen(QColor(theme.pick("#ffffff", theme.TEXT)), 1.5))
        p.drawLine(QPointF(bar.left() - 2, y), QPointF(bar.right() + 2, y))
        p.fillRect(hr, QColor(theme.BG))
        level_grid(p, hr, -deep, 0, 6 if deep <= 24 else 12)
        path = QPainterPath(QPointF(hr.left(), hr.top()))
        vals = list(self.hist)
        for i, g in enumerate(vals):
            path.lineTo(hr.left() + hr.width() * i / (len(vals) - 1), lin_y(hr, clamp(g, -deep, 0), -deep, 0))
        path.lineTo(hr.right(), hr.top())
        path.closeSubpath()
        c = QColor(theme.ACCENT)
        c.setAlpha(110)
        p.fillPath(path, c)
        p.setPen(QColor(theme.TEXT_DIM))
        p.drawText(QRectF(hr.left(), hr.bottom() + 4, hr.width(), 16), int(Qt.AlignLeft), "6 s ago")
        p.drawText(QRectF(hr.left(), hr.bottom() + 4, hr.width(), 16), int(Qt.AlignRight), "now")
        p.setPen(QColor(theme.TEXT))
        p.setFont(font(11))
        p.drawText(QRectF(hr.left() + 6, hr.top() + 4, hr.width() - 12, 18), int(Qt.AlignLeft),
                   f"Taken away now {now:+.1f} dB, the most in the last 2 s {most:+.1f} dB" if most < -.05 else "Takes nothing away now")
        if self.hasFocus():
            p.setPen(QPen(QColor(theme.ACCENT), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5))


# ---------------------------------------------------------------------- multiband
class MultiView(QWidget):
    """The four bands of the multiband compressor, each at its gain and moved by what it takes away now. Drag a split sideways, or a
    band's square up and down for its gain."""

    def __init__(self, win, key: str):
        super().__init__()
        self.win, self.key = win, key
        self.shown = [0.0] * 4
        self.drag = None
        self._cache = None
        self.setMinimumHeight(270)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.setAccessibleName("Multiband curves")
        self.setToolTip("Drag a split sideways, or a band's square up and down for its gain.")

    def area(self) -> QRectF:
        return QRectF(self.rect()).adjusted(48, 26, -14, -24)

    def values(self) -> list[float]:
        x = self.win.fx.get(self.key)
        return list(x.values) if x is not None else fx.find(self.key).defaults()

    def bands(self, v):
        rate = self.win.rate()
        key = (v[0], v[1], v[2], rate)
        if self._cache is not None and self._cache[0] == key:
            return self._cache[1]

        def lr(code, f):
            return [(code, f, 0.0, .70710678, 1)] * 2
        made = [lr(fx.LP, v[1]) + lr(fx.LP, v[0]), lr(fx.LP, v[1]) + lr(fx.HP, v[0]), lr(fx.HP, v[1]) + lr(fx.LP, v[2]), lr(fx.HP, v[1]) + lr(fx.HP, v[2])]
        got = [en.eq_curve(eq_params(b), HZ, rate) for b in made]
        self._cache = (key, got)
        return got

    def centres(self, v) -> list[float]:
        edges = [20.0, v[0], v[1], v[2], 20000.0]
        return [math.sqrt(edges[k] * edges[k + 1]) for k in range(4)]

    def grips(self, r: QRectF, v) -> list[tuple[tuple, QPointF]]:
        out = [(("split", i), QPointF(log_x(r, v[i]), r.top() + 10)) for i in range(3)]
        out += [(("gain", k), QPointF(log_x(r, c), lin_y(r, clamp(v[10 + k], -24, 12), -24, 12))) for k, c in enumerate(self.centres(v))]
        return out

    def feed(self, now: dict | None):
        for k in range(4):
            g = now["gr"][k] if now else 0.0
            self.shown[k] = g if g < self.shown[k] else self.shown[k] * .8 + g * .2
        self.update()

    def mousePressEvent(self, e):
        r, v = self.area(), self.values()
        for what, pt in self.grips(r, v):
            if math.hypot(e.position().x() - pt.x(), e.position().y() - pt.y()) < 12 or what[0] == "split" and abs(e.position().x() - pt.x()) < 5:
                self.drag = what
                return

    def mouseMoveEvent(self, e):
        r = self.area()
        if self.drag is None:
            near = any(math.hypot(e.position().x() - pt.x(), e.position().y() - pt.y()) < 12 for _w, pt in self.grips(r, self.values()))
            self.setCursor(Qt.PointingHandCursor if near else Qt.ArrowCursor)
            return
        kind, i = self.drag
        if kind == "split":
            self.win.fx.set_values(self.key, {i: round(freq_at(r, e.position().x()), 1)})
        else:
            self.win.fx.set_values(self.key, {10 + i: round(clamp(value_at(r, e.position().y(), -24, 12), -24, 24), 1)})

    def mouseReleaseEvent(self, e):
        self.drag = None

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r, v = self.area(), self.values()
        freq_grid(p, r, -24, 12, 6)
        got = self.bands(v)
        if got[0] is None:
            notice(p, r, "The sound engine isn't there, so the curves can't be drawn.")
            return
        p.save()
        p.setClipRect(r)
        for k, ys in enumerate(got):
            shift = v[10 + k] + self.shown[k]
            c = QColor(COLORS[k])
            line = [y + shift for y in ys]
            p.setPen(QPen(c, 2))
            p.setBrush(Qt.NoBrush)
            p.drawPath(curve_path(r, line, -24, 12))
        p.restore()
        for what, pt in self.grips(r, v):
            if what[0] == "split":
                p.setPen(QPen(QColor(theme.TEXT_DIM), 1, Qt.DashLine))
                p.drawLine(QPointF(pt.x(), r.top()), QPointF(pt.x(), r.bottom()))
                handle(p, pt, theme.TEXT_DIM, self.drag == what)
            else:
                p.setPen(QPen(QColor(theme.pick("#ffffff", theme.TEXT) if self.drag == what else theme.BG), 1.5))
                p.setBrush(QColor(COLORS[what[1]]))
                p.drawRect(QRectF(pt.x() - 6, pt.y() - 6, 12, 12))
        p.setFont(font(10.5, mono=True))
        for k, c in enumerate(self.centres(v)):
            x = log_x(r, c)
            p.setPen(QColor(COLORS[k]))
            p.drawText(QRectF(x - 60, r.bottom() - 36, 120, 16), Qt.AlignCenter, f"over {v[3 + k]:+.0f} dB")
            p.drawText(QRectF(x - 60, r.bottom() - 20, 120, 16), Qt.AlignCenter, f"now {self.shown[k]:+.1f} dB")
        notice(p, QRectF(r.left(), 0, r.width(), 20), "Each band at its gain, moved by what it takes away now")


# ---------------------------------------------------------------------- a band that moves
class BandView(QWidget):
    """The dynamic band: shaded, as far as it can go; the line, where it is now. Drag its point; the wheel over it changes its Q."""

    def __init__(self, win, key: str):
        super().__init__()
        self.win, self.key = win, key
        self.shown = 0.0
        self.drag = False
        self._cache = None
        self.setMinimumHeight(260)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.setAccessibleName("Dynamic band curve")
        self.setToolTip("Drag the point: sideways its frequency, up and down how far it can go. The wheel over it: its Q.")

    def area(self) -> QRectF:
        return QRectF(self.rect()).adjusted(48, 26, -14, -24)

    def values(self) -> list[float]:
        x = self.win.fx.get(self.key)
        return list(x.values) if x is not None else fx.find(self.key).defaults()

    def curve(self, v, gain: float):
        kind = int(clamp(round(v[2]), 0, 2))
        return en.eq_curve(eq_params([((fx.PK, fx.LS, fx.HS)[kind], v[0], gain, v[1] if kind == 0 else .7, 1)]), HZ, self.win.rate())

    def grip(self, r: QRectF, v) -> QPointF:
        return QPointF(log_x(r, v[0]), lin_y(r, clamp(v[5], -24, 24), -24, 24))

    def feed(self, now: dict | None):
        g = now["gr"][0] if now else 0.0
        self.shown = self.shown * .6 + g * .4
        self.update()

    def mousePressEvent(self, e):
        pt = self.grip(self.area(), self.values())
        self.drag = math.hypot(e.position().x() - pt.x(), e.position().y() - pt.y()) < 13

    def mouseMoveEvent(self, e):
        r = self.area()
        if not self.drag:
            pt = self.grip(r, self.values())
            self.setCursor(Qt.PointingHandCursor if math.hypot(e.position().x() - pt.x(), e.position().y() - pt.y()) < 13 else Qt.ArrowCursor)
            return
        self.win.fx.set_values(self.key, {0: round(clamp(freq_at(r, e.position().x()), 20, 20000), 1), 5: round(clamp(value_at(r, e.position().y(), -24, 24), -24, 24), 1)})

    def mouseReleaseEvent(self, e):
        self.drag = False

    def wheelEvent(self, e):
        v = self.values()
        pt = self.grip(self.area(), v)
        if math.hypot(e.position().x() - pt.x(), e.position().y() - pt.y()) > 16:
            e.ignore()
            return
        self.win.fx.set_values(self.key, {1: round(clamp(v[1] * 1.12 ** (e.angleDelta().y() / 120), .1, 20), 3)})
        e.accept()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r, v = self.area(), self.values()
        freq_grid(p, r, -24, 24, 6)
        full = self.curve(v, v[5])
        if full is None:
            notice(p, r, "The sound engine isn't there, so the curve can't be drawn.")
            return
        now = self.curve(v, self.shown)
        p.save()
        p.setClipRect(r)
        c = QColor(theme.ACCENT)
        c.setAlpha(45)
        p.fillPath(fill_path(r, full, -24, 24), c)
        p.setPen(QPen(QColor(theme.ACCENT), 2.2))
        p.setBrush(Qt.NoBrush)
        p.drawPath(curve_path(r, now, -24, 24))
        p.restore()
        handle(p, self.grip(r, v), theme.ACCENT, self.drag)
        notice(p, QRectF(r.left(), 0, r.width(), 20), f"Shaded: as far as it goes.  Line: now, {self.shown:+.1f} dB")


# ---------------------------------------------------------------------- the chain
class ChainDelegate(QStyledItemDelegate):
    def __init__(self, win, view):
        super().__init__(view)
        self.win = win

    def sizeHint(self, o, ix):
        return QSize(100, 50)

    def paint(self, p, o, ix):
        key = ix.data(KEY)
        win = self.win
        x = win.fx.get(key)
        if x is None:
            return
        r = QRectF(o.rect)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        sel = bool(o.state & QStyle.State_Selected)
        if sel or o.state & QStyle.State_MouseOver:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.SELECT) if sel else QColor(theme.PANEL_2))
            p.drawRoundedRect(r.adjusted(3, 1, -3, -1), 5, 5)
        if sel and self.parent().hasFocus():
            p.setPen(QPen(QColor(theme.ACCENT), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(3.5, 1.5, -3.5, -1.5), 5, 5)
        switch(p, QRectF(r.left() + 12, r.center().y() - 8, 30, 16), x.on)
        right = 88
        w = r.width() - 54 - right
        live = x.on and win.fx.on
        b = font(13, QFont.DemiBold)
        p.setFont(b)
        p.setPen(QColor(theme.TEXT) if live else QColor(theme.TEXT_DIM))
        name = ("Δ  " if x.delta else "") + fx.title_of(key)
        p.drawText(QRectF(r.left() + 52, r.top() + 6, w, 19), int(Qt.AlignVCenter), elide(name, b, w))
        s = font(11.5)
        p.setFont(s)
        p.setPen(QColor(theme.TEXT_DIM))
        what = fx.summary(key, x.values) if x.e.pro else f"{x.e.category}: {fx.summary(key, x.values)}"
        p.drawText(QRectF(r.left() + 52, r.top() + 25, w, 18), int(Qt.AlignVCenter), elide(what, s, w))
        now = win.now.get(key)
        bar = QRectF(r.right() - right + 8, r.top() + 14, 64, 6)
        p.fillRect(bar, QColor(theme.pick("#2a2a30", "#e2e2e7")))
        if now:
            g = max(now["gr"], key=abs)
            p.fillRect(QRectF(bar.left(), bar.top(), bar.width() * min(1.0, abs(g) / 24), bar.height()), QColor(theme.ACCENT if g <= 0 else theme.ACCENT_2))
        p.setFont(font(10.5, mono=True))
        if now and now["broken"]:
            p.setPen(QColor(theme.pick("#ff6b6b", theme.BAD)))
            p.drawText(QRectF(bar.left() - 4, bar.bottom() + 4, bar.width() + 8, 16), int(Qt.AlignLeft), "stopped")
        elif now and now["late"]:
            ms = now["late"] / win.rate() * 1000
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(QRectF(bar.left() - 6, bar.bottom() + 4, right - 4, 16), int(Qt.AlignLeft), f"{ms:.0f} ms late" if ms >= 10 else f"{ms:.1f} ms late")
        p.restore()


class ChainList(QListWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setItemDelegate(ChainDelegate(win, self))
        self.setAccessibleName("Chain, first to last")
        self.setFrameShape(QFrame.NoFrame)
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setStyleSheet("QListWidget { background: transparent; border: 0; outline: 0; }")
        self.currentItemChanged.connect(lambda it, _o: it is not None and win.show_item(it.data(KEY)))

    def fill(self):
        f = self.win.fx
        keys = [x.key for x in f.items]
        if keys != [self.item(i).data(KEY) for i in range(self.count())]:
            self.blockSignals(True)
            self.clear()
            for k in keys:
                it = QListWidgetItem(fx.title_of(k))
                it.setData(KEY, k)
                self.addItem(it)
            self.blockSignals(False)
        for i in range(self.count()):
            it = self.item(i)
            x = f.get(it.data(KEY))
            it.setData(Qt.AccessibleTextRole, f"{i + 1}. {fx.title_of(x.key)}, {'on' if x.on else 'off'}{', only what it changes' if x.delta else ''}")
            it.setData(Qt.AccessibleDescriptionRole, fx.summary(x.key, x.values))
            if x.key == self.win.key and self.currentItem() is not it:
                self.blockSignals(True)
                self.setCurrentItem(it)
                self.blockSignals(False)
        self.viewport().update()

    def mouseReleaseEvent(self, e):
        it = self.itemAt(e.position().toPoint())
        key = it.data(KEY) if it is not None else None
        super().mouseReleaseEvent(e)
        if key and e.button() == Qt.LeftButton and e.position().x() < self.visualItemRect(it).left() + 48:
            self.win.toggle(key)

    def keyPressEvent(self, e):
        it = self.currentItem()
        key = it.data(KEY) if it is not None else None
        alt = bool(e.modifiers() & Qt.AltModifier)
        if key and e.key() == Qt.Key_Space:
            self.win.toggle(key)
        elif key and e.key() == Qt.Key_Delete:
            self.win.remove()
        elif key and alt and e.key() in (Qt.Key_Up, Qt.Key_Down):
            self.win.shift(-1 if e.key() == Qt.Key_Up else 1)
        else:
            super().keyPressEvent(e)


# ---------------------------------------------------------------------- the window
class ProcessorsWindow(QWidget):
    _measured = Signal(str, object)

    def __init__(self, page):
        super().__init__(None, Qt.Window)
        self.page, self.player = page, page.player
        self.fx: fx.Enhancements = page.player.fx
        self.setWindowTitle(f"Processors — {paths.APP_NAME}")
        self.resize(1220, 780)
        self.quitting = False
        self.key = ""
        self.now: dict[str, dict] = {}
        self.measured: dict[str, tuple] = {}
        self._busy = False
        self._again = False
        self.view = None
        self.controls: dict[int, QWidget] = {}
        self.band_rows: list[tuple] = []
        self.where = self.delta = self.on = self.made = self.file_b = self.late = None
        # ---- along the top
        title = QLabel("Processors")
        title.setFont(font(16, QFont.DemiBold))
        self.all_on = QCheckBox("On")
        self.all_on.setToolTip("The whole chain, at once")
        self.all_on.clicked.connect(self.fx.set_all)
        self.without = QPushButton("Without")
        self.without.setToolTip("Hold it down to hear how it was")
        self.without.setAutoDefault(False)
        self.without.pressed.connect(lambda: self.fx.set_bypass(True))
        self.without.released.connect(lambda: self.fx.set_bypass(False))
        self.undo_b, self.redo_b = QPushButton("Undo"), QPushButton("Redo")
        self.undo_b.setToolTip("Undo (Ctrl+Z)")
        self.redo_b.setToolTip("Redo (Ctrl+Y)")
        self.undo_b.clicked.connect(self.undo)
        self.redo_b.clicked.connect(self.redo)
        self.chains = QPushButton("Chains")
        self.chains.setToolTip("Save the chain as a set, use a set, export or import a chain")
        cm = QMenu(self.chains)
        cm.aboutToShow.connect(lambda: self._chain_menu(cm))
        self.chains.setMenu(cm)
        self.delay = QLabel("")
        self.delay.setProperty("dim", True)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(title)
        top.addSpacing(10)
        for w in (self.all_on, self.without, self.undo_b, self.redo_b, self.chains):
            top.addWidget(w)
        top.addStretch(1)
        top.addWidget(self.delay)
        # ---- the chain
        self.list = ChainList(self)
        head = QLabel("What the sound goes through, first to last")
        head.setProperty("dim", True)
        self.add_b = QPushButton("Add")
        self.add_b.setToolTip("A processor or an enhancement, after the one chosen")
        am = QMenu(self.add_b)
        am.setToolTipsVisible(True)
        am.aboutToShow.connect(lambda: self._add_menu(am))
        self.add_b.setMenu(am)
        self.remove_b = QPushButton("Remove")
        self.remove_b.setToolTip("Takes the chosen one away (Delete)")
        self.remove_b.clicked.connect(self.remove)
        self.up_b, self.down_b = QToolButton(), QToolButton()
        for b, t, tip, by in ((self.up_b, "▲", "Earlier (Alt+Up)", -1), (self.down_b, "▼", "Later (Alt+Down)", 1)):
            b.setText(t)
            b.setToolTip(tip)
            b.setAccessibleName(tip.split(" (")[0])
            b.clicked.connect(lambda _=False, by=by: self.shift(by))
        self.unpack_b = QPushButton("Unpack")
        self.unpack_b.setToolTip("Takes an enhancement apart into the processors it's made of, with the same settings, so each can be changed")
        self.unpack_b.clicked.connect(self.unpack)
        buttons = QHBoxLayout()
        buttons.setSpacing(4)
        for w in (self.add_b, self.remove_b, self.up_b, self.down_b, self.unpack_b):
            buttons.addWidget(w)
        buttons.addStretch(1)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 6, 0)
        ll.setSpacing(6)
        ll.addWidget(head)
        ll.addWidget(self.list, 1)
        ll.addLayout(buttons)
        # ---- the one chosen
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        split = QSplitter()
        split.addWidget(left)
        split.addWidget(self.scroll)
        split.setStretchFactor(1, 1)
        split.setSizes([330, 890])
        split.setChildrenCollapsible(False)
        self.status = QLabel("")
        self.status.setProperty("dim", True)
        self._note = ""
        self._note_timer = QTimer(self, singleShot=True, interval=5000, timeout=lambda: self.note(""))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 8)
        lay.setSpacing(8)
        lay.addLayout(top)
        lay.addWidget(split, 1)
        lay.addWidget(self.status)
        for keys, slot in (("Ctrl+Z", self.undo), ("Ctrl+Y", self.redo), ("Ctrl+Shift+Z", self.redo), ("Esc", self.close)):
            QShortcut(QKeySequence(keys), self, slot)
        self._poll = QTimer(self, interval=33, timeout=self.poll)
        self._mtimer = QTimer(self, singleShot=True, interval=280, timeout=self.measure)
        self._measured.connect(self._got)
        self.fx.changed.connect(self.refresh)
        self.fx.tuned.connect(self._tuned)
        access.make_keyboard(self)
        self.refresh()

    # ---- asking
    def rate(self) -> int:
        s = self.player.state
        return int(s.out_rate) if self.player.engine is not None and s.out_rate else 48000

    def measured_for(self, key: str, values) -> tuple | None:
        m = self.measured.get(key)
        return m[2] if m is not None and m[0] == tuple(values) and m[1] == self.rate() else None

    def note(self, text: str):
        self._note = text
        if text:
            self._note_timer.start()
        self._status()

    # ---- showing
    def choose(self, key: str):
        if self.fx.get(key) is not None:
            self.show_item(key)
            self.list.fill()

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()
        self._poll.start()

    def hideEvent(self, e):
        self._poll.stop()
        if isinstance(self.view, EqView):
            self.view.flush()
        for x in self.fx.items:
            if x.delta:
                self.fx.set_delta(x.key, False)     # only for while it's looked at
        self.fx.set_bypass(False)
        super().hideEvent(e)

    def closeEvent(self, e):
        e.accept()

    def refresh(self):
        f = self.fx
        self.all_on.setChecked(f.on)
        self.undo_b.setEnabled(f.can_undo())
        self.redo_b.setEnabled(f.can_redo())
        self.without.setEnabled(bool(f.active()) or f.bypass)
        if f.get(self.key) is None:
            keys = [x.key for x in f.items]
            old = self.list.currentRow()
            self.key = ""
            self.list.fill()
            self.show_item(keys[min(max(old, 0), len(keys) - 1)] if keys else "")
        else:
            self.list.fill()
            self.fill()
            self.want_measure()
        x = f.get(self.key)
        self.remove_b.setEnabled(x is not None)
        self.unpack_b.setEnabled(x is not None and not x.e.pro)
        i = next((k for k, y in enumerate(f.items) if y.key == self.key), -1)
        self.up_b.setEnabled(i > 0)
        self.down_b.setEnabled(0 <= i < len(f.items) - 1)
        self._status()

    def _tuned(self, key: str):
        self.undo_b.setEnabled(self.fx.can_undo())
        self.redo_b.setEnabled(self.fx.can_redo())
        self.list.viewport().update()
        if key == self.key:
            self.fill()
            self.want_measure()

    def show_item(self, key: str):
        if isinstance(self.view, EqView):
            self.view.flush()
        self.key = key
        self._build()
        x = self.fx.get(key)
        self.remove_b.setEnabled(x is not None)
        self.unpack_b.setEnabled(x is not None and not x.e.pro)
        i = next((k for k, y in enumerate(self.fx.items) if y.key == key), -1)
        self.up_b.setEnabled(i > 0)
        self.down_b.setEnabled(0 <= i < len(self.fx.items) - 1)

    def _build(self):
        old = self.scroll.takeWidget()
        if old is not None:
            old.hide()
            old.deleteLater()
        self.controls, self.band_rows, self.view = {}, [], None
        self.where = self.delta = self.on = self.made = self.file_b = self.late = None
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(14, 8, 14, 14)
        l.setSpacing(10)
        x = self.fx.get(self.key)
        if x is None:
            t = QLabel("Nothing in the chain yet.\n\nAdd a processor: an equalizer, a compressor, a limiter… or unpack an enhancement to see "
                       "what it's made of.")
            t.setWordWrap(True)
            t.setProperty("dim", True)
            t.setAlignment(Qt.AlignCenter)
            row = QHBoxLayout()
            row.addStretch(1)
            for k in HEADLINE[:3]:
                b = QPushButton(fx.find(k).name)
                b.clicked.connect(lambda _=False, k=k: self.add(k))
                row.addWidget(b)
            row.addStretch(1)
            l.addStretch(1)
            l.addWidget(t)
            l.addLayout(row)
            l.addStretch(2)
            self.scroll.setWidget(w)
            access.make_keyboard(w)
            return
        e, key = x.e, x.key
        name = QLabel(fx.title_of(key))
        name.setFont(font(17, QFont.DemiBold))
        kind = QLabel("Processor" if e.pro else f"Enhancement · {e.category}")
        kind.setProperty("dim", True)
        top = QHBoxLayout()
        top.addWidget(name)
        top.addWidget(kind)
        top.addStretch(1)
        self.late = QLabel("")
        self.late.setFont(font(11.5, mono=True))
        self.late.setProperty("dim", True)
        top.addWidget(self.late)
        l.addLayout(top)
        text = QLabel(e.text)
        text.setWordWrap(True)
        text.setProperty("dim", True)
        l.addWidget(text)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.on = QCheckBox("On")
        self.on.clicked.connect(lambda v, k=key: self.fx.set_on(k, v))
        row.addWidget(self.on)
        if e.pro:
            lab = QLabel("Works on")
            self.where = Pick(e.sliders[-1])
            self.where.setToolTip("Left and right as they are, only the middle (what's the same in both) or the sides (what differs), only one "
                                  "side, or middle and sides each by itself. What it leaves alone stays exactly in time with it.")
            self.where.activated.connect(lambda i, k=key, n=len(e.sliders) - 1: self.fx.set_value(k, n, float(i)))
            row.addWidget(lab)
            row.addWidget(self.where)
        self.delta = QCheckBox("Only what it changes (Δ)")
        self.delta.setToolTip("Hear only the difference it makes: what comes out less what went in, in time. While this window is open.")
        self.delta.clicked.connect(lambda v, k=key: self.fx.set_delta(k, v))
        row.addWidget(self.delta)
        row.addStretch(1)
        reset = QPushButton("As it comes")
        reset.setToolTip("All its settings back as they come")
        reset.clicked.connect(lambda _=False, k=key: self.fx.reset(k))
        row.addWidget(reset)
        l.addLayout(row)
        if e.view == "eq":
            self.view = EqView(self, key)
        elif e.view in ("comp", "gate", "limit"):
            self.view = DynView(self, key, e.view)
        elif e.view == "multiband":
            self.view = MultiView(self, key)
        elif e.view == "dyn":
            self.view = BandView(self, key)
        if self.view is not None:
            l.addWidget(self.view, 0 if isinstance(self.view, DynView) else 3)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        skip = set()
        if e.view == "eq":
            skip = set(range(fx.LPB * 5))
            bands = QGridLayout()
            bands.setHorizontalSpacing(8)
            bands.setVerticalSpacing(4)
            for c, t in enumerate(("", "Kind", "Frequency", "Gain", "Q", "Slope")):
                h = QLabel(t)
                h.setProperty("dim", True)
                bands.addWidget(h, 0, c)
            for b in range(fx.LPB):
                dot = QLabel(f"{b + 1}")
                dot.setFixedWidth(24)
                dot.setAlignment(Qt.AlignCenter)
                dot.setStyleSheet(f"background: {COLORS[b]}; color: #111114; border-radius: 9px; font-weight: 700;")
                dot.setFixedHeight(18)
                bands.addWidget(dot, b + 1, 0)
                cells = []
                for c in range(5):
                    i = b * 5 + c
                    w2 = self.control(i, e.sliders[i])
                    w2.setAccessibleName(f"Band {b + 1}, {('kind', 'frequency', 'gain', 'Q', 'slope')[c]}")
                    bands.addWidget(w2, b + 1, c + 1)
                    cells.append(w2)
                self.band_rows.append(tuple(cells))
            l.addLayout(bands)
        shown = [(i, s) for i, s in enumerate(e.sliders) if i not in skip and not (e.pro and i == len(e.sliders) - 1)]
        half = (len(shown) + 1) // 2 if len(shown) > 6 else len(shown)
        for n, (i, s) in enumerate(shown):
            col, r = (0, n) if n < half else (3, n - half)
            lab = QLabel(s.name)
            lab.setProperty("dim", True)
            grid.addWidget(lab, r, col)
            grid.addWidget(self.control(i, s), r, col + 1)
        grid.setColumnStretch(2, 1)
        grid.setColumnMinimumWidth(2, 24)
        grid.setColumnStretch(5, 1)
        l.addLayout(grid)
        if e.file:
            self.file_b = QPushButton("Choose a recording…")
            self.file_b.setToolTip("The recording of a room or device (an impulse response) it's made from")
            self.file_b.clicked.connect(lambda _=False, k=key: self.choose_file(k))
            l.addWidget(self.file_b)
        if not e.pro:
            h = QLabel("What it's made of")
            h.setFont(font(13, QFont.DemiBold))
            l.addWidget(h)
            self.made = QLabel("")
            self.made.setWordWrap(True)
            self.made.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.made.setFont(font(11.5, mono=True))
            l.addWidget(self.made)
            up = QPushButton("Unpack into these processors")
            up.setToolTip("Puts these processors in its place, with the same settings, so each can be changed; it sounds the same")
            up.clicked.connect(self.unpack)
            r2 = QHBoxLayout()
            r2.addWidget(up)
            r2.addStretch(1)
            l.addLayout(r2)
        if not isinstance(self.view, (EqView, MultiView, BandView)):
            l.addStretch(1)
        self.scroll.setWidget(w)
        access.make_keyboard(w)
        self.fill()
        self.want_measure()

    def control(self, i: int, s: fx.Slider) -> QWidget:
        k = self.key
        if s.choices:
            c = Pick(s)
            c.activated.connect(lambda v, i=i, k=k: self.fx.set_value(k, i, float(v)))
        else:
            c = Num(s)
            c.valueChanged.connect(lambda v, i=i, k=k: self.fx.set_value(k, i, v))
        self.controls[i] = c
        return c

    def fill(self):
        x = self.fx.get(self.key)
        if x is None:
            return
        for i, c in self.controls.items():
            if not c.hasFocus() or isinstance(c, Pick):
                c.put(x.values[i])
        for b, (kind, freq, gain, q, slope) in enumerate(self.band_rows):
            code = fx.EQ_CODES[int(clamp(round(x.values[b * 5]), 0, len(fx.EQ_CODES) - 1))]
            cut = code in (fx.LP, fx.HP)
            freq.setEnabled(code >= 0)
            gain.setEnabled(code in GAIN_KINDS)
            q.setEnabled(code >= 0 and not (cut and int(round(x.values[b * 5 + 4])) > 0))
            slope.setEnabled(cut)
        if self.where is not None:
            self.where.put(x.values[-1])
        self.on.setChecked(x.on)
        self.delta.setChecked(x.delta)
        self.delta.setEnabled(self.fx.can_delta(x.key))
        if not self.delta.isEnabled():
            self.delta.setToolTip("Only for one processor alone: unpack it to hear one of its processors this way")
        if self.made is not None:
            self.made.setText(self.made_of(x))
        if self.file_b is not None:
            self.file_b.setText(os.path.basename(x.file) if x.file else "Choose a recording…")
        if self.view is not None:
            self.view.update()

    def made_of(self, x: fx.Item) -> str:
        try:
            parts = x.e.rack(x.values)
        except (ArithmeticError, ValueError):
            return ""
        out = []
        for kind, p in parts:
            for d in fx.processors_of(kind, p, x.file):
                e = fx.find(d["key"])
                v = d["values"]
                if e.view == "eq":
                    bits = ["; ".join(EqView.describe_values(v, b) for b in range(fx.LPB) if int(round(v[b * 5])))]
                    if v[fx.LPB * 5]:
                        bits.append(f"output {v[fx.LPB * 5]:+.1f} dB")
                else:
                    bits = [fx.setting_text(s, y) for s, y in zip(e.sliders[:-1], v)]
                where = int(round(v[-1]))
                out.append(f"{e.name}{' (' + fx.WHERE_NAMES[where].lower() + ')' if where else ''}: " + (", ".join(bits) or "flat"))
        return "\n".join(out) or "Nothing the engine runs."

    def _status(self):
        s = self.player.state
        bits = []
        if self._note:
            bits.append(self._note)
        if self.player.engine is not None and s.fx_n:
            bits.append(f"{s.fx_load * 100:.1f} % of one processor core")
        self.status.setText("   ·   ".join(bits))
        if self.player.engine is not None and s.fx_n and s.out_rate:
            ms = s.fx_lat / s.out_rate * 1000
            self.delay.setText(f"Delay of everything: {ms:.1f} ms ({s.fx_lat} samples), made up for in the time shown" if s.fx_lat else "No delay")
        else:
            self.delay.setText("")

    # ---- what it's doing
    def poll(self):
        eng = self.player.engine
        now: dict[str, dict] = {}
        if eng is not None:
            for x in self.fx.active():
                n = len(self.fx.parts(x))
                reads = [r for r in (eng.fx_read(x.id + i) for i in range(n)) if r is not None]
                if reads:
                    now[x.key] = {"gr": [max((r.gr[k] for r in reads), key=abs) for k in range(4)], "pin": reads[0].peak_in, "pout": reads[-1].peak_out,
                                  "late": sum(r.late for r in reads), "broken": any(r.broken for r in reads), "level": reads[0].level}
        self.now = now
        self.list.viewport().update()
        if self.view is not None and hasattr(self.view, "feed"):
            self.view.feed(now.get(self.key))
        if self.late is not None:
            d = now.get(self.key)
            bits = []
            if d:
                bits.append(f"in {db(d['pin']):6.1f}  out {db(d['pout']):6.1f} dBFS")
                if d["late"]:
                    bits.append(f"{d['late'] / self.rate() * 1000:.2f} ms late ({d['late']} samples)")
                if d["broken"]:
                    bits.append("stopped: it gave out a fault")
            self.late.setText("   ".join(bits))
        self._status()

    def want_measure(self):
        self._mtimer.start()

    def measure(self):
        x = self.fx.get(self.key)
        if x is None or x.e.view not in ("eq", "comp", "gate", "limit"):
            return
        if self.measured_for(x.key, x.values) is not None:
            return
        if self._busy:
            self._again = True
            return
        try:
            parts = x.e.rack(x.values)
        except (ArithmeticError, ValueError):
            return
        rack = []
        for i, (kind, p) in enumerate(parts):
            p = (list(p) + [0.0] * (fx.DELTA + 1))[:max(len(p), fx.DELTA + 1)]
            p[fx.WHERE] = p[fx.DELTA] = 0.0     # the processor itself, on both sides
            rack.append((i + 1, kind, p))
        self._busy = True
        lo = -90 if x.e.view == "gate" else -60
        slow = max([v for s, v in zip(x.e.sliders, x.values) if s.unit == "ms" and s.name in ("Attack", "Hold", "Release")] + [0.0])
        secs = clamp(.4 + 8 * slow / 1000, .5, 8)      # long enough to have settled
        threading.Thread(target=self._measure, args=(x.key, tuple(x.values), self.rate(), x.e.view, rack, lo, secs), daemon=True).start()

    def _measure(self, key, values, rate, view, rack, lo, secs):  # thread
        data = None
        try:
            if view == "eq":
                got = en.fx_response(rack, SEEN, rate, 3.0)
                data = (SEEN, got[0], got[1]) if got else None
            else:
                levels = [float(v) for v in range(lo, 1, 3)]
                got = en.fx_curve(rack, levels, rate, 1000.0, secs)
                data = (levels, got) if got else None
        except (OSError, ValueError, ArithmeticError):
            data = None
        self._measured.emit(key, (values, rate, data))

    def _got(self, key: str, d):
        self._busy = False
        if d[2] is not None:
            self.measured[key] = d
            while len(self.measured) > 40:
                self.measured.pop(next(iter(self.measured)))
        if self._again:
            self._again = False
            self.measure()
        if self.view is not None:
            self.view.update()

    # ---- doing
    def toggle(self, key: str):
        x = self.fx.get(key)
        if x is not None:
            self.fx.set_on(key, not x.on)
            access.announce(self, f"{fx.title_of(key)} {'on' if not x.on else 'off'}")

    def add(self, key: str):
        at = next((i + 1 for i, y in enumerate(self.fx.items) if y.key == self.key), len(self.fx.items))
        if len(self.fx.items) >= fx.MOST:
            self.note(f"No more than {fx.MOST} at once.")
            return
        x = self.fx.add(key, another=True, at=at)
        if x is None:
            return
        self.choose(x.key)
        access.announce(self, f"{fx.title_of(x.key)} added")
        if x.e.file and not x.file:
            QTimer.singleShot(0, lambda: self.choose_file(x.key))

    def remove(self):
        if self.fx.get(self.key) is not None:
            name = fx.title_of(self.key)
            self.fx.remove(self.key)
            access.announce(self, f"{name} taken away")

    def shift(self, by: int):
        if self.fx.get(self.key) is not None:
            self.fx.move(self.key, by)
            self.list.setFocus()

    def unpack(self):
        x = self.fx.get(self.key)
        if x is None or x.e.pro:
            return
        name = x.e.name
        keys = self.fx.unpack(x.key)
        if keys:
            self.choose(keys[0])
            self.note(f"{name} is now {len(keys)} processor{'s' if len(keys) != 1 else ''}; it sounds the same.")
        else:
            self.note("That can't be unpacked here: there would be too many at once.")

    def undo(self):
        if isinstance(self.view, EqView):
            self.view.flush()
        if not self.fx.undo():
            self.note("Nothing to undo.")

    def redo(self):
        if not self.fx.redo():
            self.note("Nothing to redo.")

    def choose_file(self, key: str):
        f, _ = QFileDialog.getOpenFileName(self, "A recording of an impulse", "", "Sound (*.wav *.flac *.aif *.aiff *.wv *.ogg *.mp3)")
        if f:
            self.fx.set_file(key, f)
            self.player.load_impulses()

    def _add_menu(self, m: QMenu):
        m.clear()
        for k in HEADLINE:
            e = fx.find(k)
            a = m.addAction(e.name, lambda k=k: self.add(k))
            a.setToolTip(e.text)
        o = m.addMenu("Other processors")
        o.setToolTipsVisible(True)
        for e in sorted((e for e in fx.PROCS if e.key not in HEADLINE), key=lambda e: e.name):
            a = o.addAction(e.name, lambda k=e.key: self.add(k))
            a.setToolTip(e.text)
        m.addSeparator()
        en_ = m.addMenu("Enhancements")
        for c in fx.CATEGORIES:
            cm = en_.addMenu(c)
            cm.setToolTipsVisible(True)
            for e in fx.ALL:
                if e.category == c:
                    a = cm.addAction(e.name, lambda k=e.key: self.add(k))
                    a.setToolTip(e.text)
                    a.setEnabled(self.fx.get(e.key) is None)

    def _chain_menu(self, m: QMenu):
        m.clear()
        f = self.fx
        m.addAction("Save the chain as a set…", self.save_set).setEnabled(bool(f.items))
        if f.own:
            s = m.addMenu("Your sets")
            for n in sorted(f.own):
                s.addAction(n.replace("&", "&&"), lambda n=n: f.use_set(n))
        s = m.addMenu("Ready-made sets")
        for n, _i in fx.SETS:
            s.addAction(n.replace("&", "&&"), lambda n=n: f.use_set(n))
        m.addSeparator()
        m.addAction("Export the chain to a file…", self.export_chain).setEnabled(bool(f.items))
        m.addAction("Import a chain from a file…", self.import_chain)
        m.addSeparator()
        m.addAction("Clear the chain", f.clear).setEnabled(bool(f.items))

    def save_set(self):
        name, ok = QInputDialog.getText(self, "Save as a set", "Name:", text="")
        if ok and name.strip():
            self.fx.save_set(name)
            self.note(f"Saved as “{' '.join(name.split())[:60]}”")

    def export_chain(self):
        where = os.path.join(os.path.expanduser("~"), "Documents", "Lyrelight chain.json")
        path, _ = QFileDialog.getSaveFileName(self, "Export the chain", where, "Lyrelight chain (*.json)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as out:
                out.write(self.fx.chain_text())
            self.note(f"Exported: {path}")
        except OSError as err:
            self.note(f"It couldn't be written: {err.strerror or err}")

    def import_chain(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import a chain", os.path.join(os.path.expanduser("~"), "Documents"), "Lyrelight chain (*.json);;All files (*)")
        if not path:
            return
        try:
            if os.path.getsize(path) > 2_000_000:
                raise ValueError
            with open(path, encoding="utf-8") as src:
                text = src.read()
        except (OSError, ValueError, UnicodeDecodeError):
            text = ""
        if text and self.fx.use_chain_text(text):
            self.note(f"Imported: {os.path.basename(path)}")
            if self.fx.items:
                self.choose(self.fx.items[0].key)
        else:
            self.note("That isn't a chain Lyrelight can read.")
