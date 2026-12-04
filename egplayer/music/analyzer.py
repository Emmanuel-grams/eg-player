"""The analyzer: a window of its own, as large as you like and on any screen. Spectrum (with averaging, slope, a held curve and a
reference from any song), spectrogram, phase between left and right, and a histogram of levels. The engine does the arithmetic
(shell/egana.h); this draws it."""
from __future__ import annotations

import math
import os
import subprocess
import threading
import time
from array import array

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QLabel, QMenu, QPushButton, QStackedWidget, QToolButton, QVBoxLayout,
                               QWidget)

from .. import access, motion, paths, theme
from . import engine as eng
from .ui import font

VIEWS = ("Spectrum", "Spectrogram", "Phase", "Levels")
SIZES = (2048, 4096, 8192, 16384, 32768, 65536)
WINDOWS = ((eng.HANN, "Hann"), (eng.BLACKMAN_HARRIS, "Blackman-Harris"), (eng.FLAT_TOP, "Flat top: exact levels"))
CHANNELS = ((eng.BOTH, "Left and right"), (eng.PAIR, "Left and right apart"), (eng.LEFT, "Left"), (eng.RIGHT, "Right"),
            (eng.MID, "Middle (L+R)"), (eng.SIDE, "Sides (L−R)"))
AVERAGES = ((0.0, "No average"), (0.4, "Short average"), (3.0, "Long average"), (-1.0, "Endless average"))
SLOPES = ((0.0, "No slope"), (3.0, "+3 dB/octave"), (4.5, "+4.5 dB/octave"))
RANGES = (((-120, 0), "−120 to 0 dB"), ((-90, 6), "−90 to +6 dB"), ((-60, 0), "−60 to 0 dB"), ((-40, 10), "−40 to +10 dB"))
POINTS = ((eng.SOURCE, "Decoded"), (eng.PROCESSED, "Enhanced"), (eng.OUTPUT, "Output"))
LOW, HIGH = 20.0, 20000.0
NOTES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
L_COL, R_COL, REF_COL, HOLD_COL = QColor("#5a9cff"), QColor("#ff6fa8"), QColor("#ffb547"), QColor(255, 255, 255, 150)


def note(f: float) -> str:
    if f <= 0:
        return ""
    n = 12 * math.log2(f / 440) + 69
    k = round(n)
    return f"{NOTES[k % 12]}{k // 12 - 1} {round((n - k) * 100):+d} ct"


def hz(f: float) -> str:
    return f"{f / 1000:.2f} kHz" if f >= 1000 else f"{f:.1f} Hz"


def colours() -> list[int]:
    """Quiet to loud: black, deep blue, violet, red, orange, yellow, white."""
    stops = ((0, (0, 0, 0)), (.18, (12, 18, 80)), (.38, (96, 30, 140)), (.58, (200, 40, 70)), (.75, (255, 130, 30)), (.9, (255, 220, 80)), (1, (255, 255, 255)))
    out = []
    for i in range(256):
        x = i / 255
        for (a, ca), (b, cb) in zip(stops, stops[1:]):
            if a <= x <= b:
                k = (x - a) / (b - a)
                c = [round(ca[j] + (cb[j] - ca[j]) * k) for j in range(3)]
                out.append(0xFF000000 | c[0] << 16 | c[1] << 8 | c[2])
                break
    return out


class Plot(QWidget):
    """What every view shares: the plot's place, the axis of frequency and the pointer."""
    pointed = Signal(str)
    M = (48, 12, 10, 26)        # margins: left, right, top, bottom

    def __init__(self, a: Analyzer):
        super().__init__()
        self.a = a
        self.setMouseTracking(True)
        self.setMinimumSize(420, 220)
        self._mouse: QPointF | None = None

    def area(self) -> QRectF:
        l, r, t, b = self.M
        return QRectF(l, t, max(10, self.width() - l - r), max(10, self.height() - t - b))

    def fx(self, f: float, r: QRectF) -> float:
        return r.left() + math.log(max(f, 1e-3) / LOW) / math.log(HIGH / LOW) * r.width()

    def f_at(self, x: float, r: QRectF) -> float:
        return LOW * math.exp((x - r.left()) / r.width() * math.log(HIGH / LOW))

    def grid(self, p: QPainter, r: QRectF, ys: list[tuple[float, str]]):
        p.fillRect(self.rect(), QColor(theme.BG))
        p.fillRect(r, QColor("#0d0d10"))
        p.setFont(font(9.5, mono=True))
        for f in (20, 30, 40, 50, 60, 70, 80, 90, 100, 200, 300, 400, 500, 600, 700, 800, 900, 1000, 2000, 3000, 4000, 5000, 6000, 7000,
                  8000, 9000, 10000, 20000):
            x = self.fx(f, r)
            major = str(f)[0] in "125"
            p.setPen(QColor(255, 255, 255, 34 if major else 14))
            p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            if f in (20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000):
                p.setPen(QColor(theme.TEXT_DIM))
                p.drawText(QRectF(x - 30, r.bottom() + 4, 60, 14), Qt.AlignCenter, f"{f // 1000}k" if f >= 1000 else str(f))
        for y, text in ys:
            p.setPen(QColor(255, 255, 255, 22))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(QRectF(0, y - 7, self.M[0] - 6, 14), Qt.AlignRight | Qt.AlignVCenter, text)

    def mouseMoveEvent(self, e):
        self._mouse = e.position()
        self.update()

    def leaveEvent(self, e):
        self._mouse = None
        self.pointed.emit("")
        self.update()

    def cursor_line(self, p: QPainter, r: QRectF):
        if self._mouse is not None and r.contains(self._mouse):
            p.setPen(QPen(QColor(255, 255, 255, 90), 1, Qt.DashLine))
            p.drawLine(QPointF(self._mouse.x(), r.top()), QPointF(self._mouse.x(), r.bottom()))


class SpectrumView(Plot):
    def __init__(self, a: Analyzer):
        super().__init__(a)
        self.setAccessibleName("Spectrum")
        self.cols = 0
        self.live: list[float] = []
        self.live2: list[float] = []
        self.avg: list[float] = []         # power
        self.avg2: list[float] = []
        self.hold: list[float] = []        # dB, as shown
        self.n = 0
        self._t = 0.0

    def reset(self):
        self.cols = 0
        self.avg, self.avg2, self.hold = [], [], []
        self.n = 0

    def feed(self, a: list[float], b: list[float] | None):
        A = self.a
        if len(a) != self.cols:
            self.cols = len(a)
            self.avg, self.avg2, self.hold, self.n = [], [], [], 0
        self.live, self.live2 = a, b or []
        now = time.monotonic()
        dt, self._t = min(.5, now - self._t), now
        tau = A.average
        if tau == 0:
            self.avg = [10 ** (v / 10) for v in a]
            self.avg2 = [10 ** (v / 10) for v in b] if b else []
        else:
            self.n += 1
            k = 1 / self.n if tau < 0 else 1 - math.exp(-dt / tau)
            if not self.avg or self.n == 1:
                self.avg = [10 ** (v / 10) for v in a]
                self.avg2 = [10 ** (v / 10) for v in b] if b else []
            else:
                self.avg = [x + k * (10 ** (v / 10) - x) for x, v in zip(self.avg, a)]
                if b and self.avg2:
                    self.avg2 = [x + k * (10 ** (v / 10) - x) for x, v in zip(self.avg2, b)]
        if A.holding:
            shown = self.shown(self.avg)
            self.hold = shown if not self.hold else [max(h, v) for h, v in zip(self.hold, shown)]
        self.update()

    def tilt(self, c: int) -> float:
        s = self.a.slope
        if not s or not self.cols:
            return 0.0
        f = LOW * math.exp(math.log(HIGH / LOW) * (c + .5) / self.cols)
        return s * math.log2(f / 1000)

    def shown(self, power: list[float]) -> list[float]:
        return [10 * math.log10(v + 1e-30) + self.tilt(c) for c, v in enumerate(power)]

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.area()
        lo, hi = self.a.range
        fy = lambda v: r.bottom() - (max(lo - 5, min(hi + 5, v)) - lo) / (hi - lo) * r.height()
        step = 10 if hi - lo <= 70 else 20
        self.grid(p, r, [(fy(v), f"{v:+d}" if v else "0") for v in range(hi - hi % step, lo - 1, -step)])
        p.setClipRect(r)
        cols = self.cols
        xs = [r.left() + (c + .5) / cols * r.width() for c in range(cols)] if cols else []

        def line(vals, colour, width, fill=False):
            if not vals:
                return
            path = QPainterPath(QPointF(xs[0], fy(vals[0])))
            for x, v in zip(xs[1:], vals[1:]):
                path.lineTo(x, fy(v))
            if fill:
                area = QPainterPath(path)
                area.lineTo(xs[-1], r.bottom())
                area.lineTo(xs[0], r.bottom())
                c = QColor(colour)
                c.setAlpha(48)
                p.fillPath(area, c)
            p.setPen(QPen(colour, width))
            p.drawPath(path)
        ref = self.a.reference_shown(cols)
        if ref:
            line(ref, REF_COL, 1.4)
        pair = self.a.chan == eng.PAIR
        if self.avg:
            if self.a.average != 0:
                line([v + self.tilt(c) for c, v in enumerate(self.live)], QColor(255, 255, 255, 40), 1.0)
            line(self.shown(self.avg), L_COL if pair else QColor("#8ea6ff"), 1.6, fill=not pair)
            if pair and self.avg2:
                line(self.shown(self.avg2), R_COL, 1.6)
        if self.hold:
            line(self.hold, HOLD_COL, 1.0)
        p.setClipping(False)
        self.cursor_line(p, r)
        if self._mouse is not None and r.contains(self._mouse) and cols:
            c = max(0, min(cols - 1, int((self._mouse.x() - r.left()) / r.width() * cols)))
            f = self.f_at(self._mouse.x(), r)
            parts = [hz(f), note(f)]
            if self.avg:
                parts.append(f"{self.shown(self.avg)[c]:.1f} dB")
            if pair and self.avg2:
                parts[-1] = f"L {self.shown(self.avg)[c]:.1f} · R {self.shown(self.avg2)[c]:.1f} dB"
            if ref:
                parts.append(f"reference {ref[c]:.1f} dB")
            self.pointed.emit("   ·   ".join(parts))
        p.end()


class SpectrogramView(Plot):
    def __init__(self, a: Analyzer):
        super().__init__(a)
        self.setAccessibleName("Spectrogram")
        self.img: QImage | None = None
        self.lut = colours()
        self.M = (48, 12, 10, 26)

    def reset(self):
        self.img = None

    def rows(self) -> int:
        return int(self.area().height())

    def feed(self, col: list[float]):
        r = self.area()
        w, h = int(r.width()), len(col)
        if self.img is None or self.img.width() != w or self.img.height() != h:
            self.img = QImage(w, h, QImage.Format_RGB32)
            self.img.fill(0xFF000000)
        img = self.img
        q = QPainter(img)
        q.drawImage(-1, 0, img)
        q.end()
        lo, hi = self.a.range
        lut, span = self.lut, hi - lo
        for y in range(h):
            v = col[h - 1 - y]
            k = int((v - lo) / span * 255)
            img.setPixel(w - 1, y, lut[0 if k < 0 else 255 if k > 255 else k])
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        r = self.area()
        h = r.height()
        fy = lambda f: r.bottom() - math.log(f / LOW) / math.log(HIGH / LOW) * h
        p.fillRect(self.rect(), QColor(theme.BG))
        if self.img is not None:
            p.drawImage(r.topLeft(), self.img)
        else:
            p.fillRect(r, QColor("#000000"))
        p.setFont(font(9.5, mono=True))
        for f in (50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000):
            y = fy(f)
            p.setPen(QColor(255, 255, 255, 30))
            p.drawLine(QPointF(r.left(), y), QPointF(r.left() + 6, y))
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(QRectF(0, y - 7, self.M[0] - 6, 14), Qt.AlignRight | Qt.AlignVCenter, f"{f // 1000}k" if f >= 1000 else str(f))
        p.drawText(QRectF(r.left(), r.bottom() + 4, r.width(), 14), Qt.AlignLeft, "earlier")
        p.drawText(QRectF(r.left(), r.bottom() + 4, r.width(), 14), Qt.AlignRight, "now")
        if self._mouse is not None and r.contains(self._mouse):
            f = LOW * math.exp((r.bottom() - self._mouse.y()) / h * math.log(HIGH / LOW))
            p.setPen(QPen(QColor(255, 255, 255, 90), 1, Qt.DashLine))
            p.drawLine(QPointF(r.left(), self._mouse.y()), QPointF(r.right(), self._mouse.y()))
            self.pointed.emit(f"{hz(f)}   ·   {note(f)}")
        p.end()


class PhaseView(Plot):
    def __init__(self, a: Analyzer):
        super().__init__(a)
        self.setAccessibleName("Phase between left and right")
        self.phase: list[float] = []
        self.level: list[float] = []
        self.dots: list[float] = []
        self.corr = 0.0
        self.M = (48, 220, 10, 26)

    def reset(self):
        self.phase, self.level = [], []

    def feed(self, ph, lvl, dots, corr):
        self.phase, self.level, self.dots, self.corr = ph, lvl, dots or [], corr
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.area()
        fy = lambda deg: r.top() + (180 - deg) / 360 * r.height()
        self.grid(p, r, [(fy(d), f"{d:+d}°" if d else "0°") for d in (180, 90, 0, -90, -180)])
        if self.phase:
            top = max(self.level)
            cols = len(self.phase)
            for c, (ph, lv) in enumerate(zip(self.phase, self.level)):
                a = (lv - (top - 60)) / 60
                if a <= 0:
                    continue
                x = r.left() + (c + .5) / cols * r.width()
                col = QColor(L_COL if abs(ph) < 90 else REF_COL if abs(ph) < 150 else QColor("#ff5a4c"))
                col.setAlphaF(min(1.0, .15 + .85 * a))
                p.setPen(QPen(col, 2.2))
                p.drawPoint(QPointF(x, fy(ph)))
        self.cursor_line(p, r)
        if self._mouse is not None and r.contains(self._mouse) and self.phase:
            c = max(0, min(len(self.phase) - 1, int((self._mouse.x() - r.left()) / r.width() * len(self.phase))))
            f = self.f_at(self._mouse.x(), r)
            self.pointed.emit(f"{hz(f)}   ·   right {self.phase[c]:+.0f}° from left   ·   {self.level[c]:.1f} dB")
        # the goniometer: the same on both sides is upright, opposite is sideways
        g = QRectF(self.width() - 204, r.top(), 192, 192)
        p.fillRect(g, QColor("#0d0d10"))
        p.setPen(QColor(255, 255, 255, 26))
        p.drawLine(g.topLeft(), g.bottomRight())
        p.drawLine(g.topRight(), g.bottomLeft())
        p.drawLine(QPointF(g.center().x(), g.top()), QPointF(g.center().x(), g.bottom()))
        if self.dots:
            top = max(.05, max(abs(v) for v in self.dots))
            c0 = g.center()
            p.setClipRect(g)
            p.setPen(QPen(QColor(142, 166, 255, 140), 1.4))
            for k in range(0, len(self.dots), 2):
                lv, rv = self.dots[k] / top, self.dots[k + 1] / top
                p.drawPoint(QPointF(c0.x() + (rv - lv) * 64, c0.y() - (lv + rv) * 64))
            p.setClipping(False)
        p.setFont(font(11, mono=True))
        p.setPen(QColor(theme.TEXT))
        p.drawText(QRectF(g.left(), g.bottom() + 8, g.width(), 18), Qt.AlignCenter, f"correlation {self.corr:+.2f}")
        p.setFont(font(10))
        p.setPen(QColor(theme.TEXT_DIM))
        p.drawText(QRectF(g.left(), g.bottom() + 28, g.width(), 40), Qt.AlignCenter | Qt.TextWordWrap,
                   "Upright: alike on both sides. Sideways: opposite, which cancels in mono.")
        p.end()


class LevelsView(Plot):
    def __init__(self, a: Analyzer):
        super().__init__(a)
        self.setAccessibleName("Histogram of levels")
        self.hist: list[int] = []
        self.out: eng.MeterOut | None = None
        self.M = (48, 12, 10, 26)

    def reset(self):
        self.hist = []

    def feed(self, hist, out):
        self.hist, self.out = hist, out
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.area()
        p.fillRect(self.rect(), QColor(theme.BG))
        p.fillRect(r, QColor("#0d0d10"))
        fx = lambda db: r.left() + (db + 100) / 100 * r.width()
        p.setFont(font(9.5, mono=True))
        for db in range(-100, 1, 10):
            x = fx(db)
            p.setPen(QColor(255, 255, 255, 22))
            p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(QRectF(x - 24, r.bottom() + 4, 48, 14), Qt.AlignCenter, f"{db}")
        B = eng.LVB
        h = self.hist
        lines = []
        if len(h) >= 2 * (B + 2):
            for side, colour in ((0, L_COL), (1, R_COL)):
                part = h[side * (B + 2): side * (B + 2) + B]
                total = sum(h[side * (B + 2): (side + 1) * (B + 2)])
                if not total:
                    continue
                top = max(part) or 1
                path = QPainterPath(QPointF(fx(-100), r.bottom()))
                for k, n in enumerate(part):
                    y = r.bottom() - (math.log10(1 + n) / math.log10(1 + top)) * r.height() * .92
                    path.lineTo(fx(-100 + k / 2), y)
                    path.lineTo(fx(-100 + (k + 1) / 2), y)
                path.lineTo(fx(0), r.bottom())
                c = QColor(colour)
                c.setAlpha(70)
                p.fillPath(path, c)
                p.setPen(QPen(colour, 1.2))
                p.drawPath(path)
                # where half of the music lies, and the loudest tenth
                sound = total - h[side * (B + 2) + B]
                if sound:
                    def at(share):
                        seen = h[side * (B + 2) + B + 1]
                        for k in range(B - 1, -1, -1):
                            seen += part[k]
                            if seen >= share * sound:
                                return -100 + k / 2
                        return -100.0
                    lines.append(f"{'LR'[side]}: half of it above {at(.5):.1f} dBFS, a tenth above {at(.1):.1f}, "
                                 f"{h[side * (B + 2) + B + 1]} samples at full scale")
        p.setFont(font(10.5))
        p.setPen(QColor(theme.TEXT))
        o = self.out
        if o is not None and o.seconds > 0:
            pk = max(o.peak_max[0], o.peak_max[1])
            rms = max(o.rms[0], o.rms[1])
            lines.insert(0, f"Highest sample {pk:.1f} dBFS   ·   RMS now {rms:.1f} dBFS   ·   crest {pk - rms:.1f} dB")
        for k, t in enumerate(lines):
            p.drawText(QRectF(r.left() + 10, r.top() + 8 + k * 18, r.width() - 20, 16), Qt.AlignLeft, t)
        if not lines:
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(r, Qt.AlignCenter, "Nothing measured yet: play something.")
        p.end()


class Analyzer(QWidget):
    """The window."""

    referenceReady = Signal(object, str)

    def __init__(self, page):
        super().__init__(None, Qt.Window)
        self.page, self.qs, self.player = page, page.qs, page.player
        self.setWindowTitle(f"Analyzer — {paths.APP_NAME}")
        self.setObjectName("analyzerWindow")
        self.resize(1120, 640)
        g = lambda k, d, t: self.qs.value("music/ana_" + k, d, type=t)
        self.view = g("view", 0, int) if g("view", 0, int) in range(4) else 0
        self.point = g("point", eng.SOURCE, int) if g("point", eng.SOURCE, int) in (0, 1, 2) else eng.SOURCE
        self.chan = g("chan", eng.BOTH, int) if g("chan", eng.BOTH, int) in dict(CHANNELS) else eng.BOTH
        self.size = g("size", 16384, int) if g("size", 16384, int) in SIZES else 16384
        self.window = g("window", eng.HANN, int) if g("window", eng.HANN, int) in dict(WINDOWS) else eng.HANN
        self.average = g("average", 0.4, float) if g("average", 0.4, float) in dict(AVERAGES) else 0.4
        self.slope = g("slope", 0.0, float) if g("slope", 0.0, float) in dict(SLOPES) else 0.0
        rng = str(self.qs.value("music/ana_range", "-120,0"))
        self.range = next((v for v, _ in RANGES if f"{v[0]},{v[1]}" == rng), RANGES[0][0])
        self.holding = False
        self.frozen = False
        self.reference: tuple[list[float], list[float], str] | None = None     # frequencies, dB, name
        self.match = True
        self._tick = 0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(4)
        self.view_buttons = self._segments(top, [(i, n) for i, n in enumerate(VIEWS)], lambda v: self.set_view(v), "View")
        top.addSpacing(18)
        self.point_buttons = self._segments(top, POINTS, self.set_point, "Measure")
        top.addSpacing(12)
        self.chan_box = self._combo(top, CHANNELS, self.chan, lambda v: self._set("chan", v), "Channels")
        top.addStretch(1)
        lay.addLayout(top)
        self.stack = motion.pages(QStackedWidget(), 0)
        self.spectrum, self.gram, self.phase, self.levels = SpectrumView(self), SpectrogramView(self), PhaseView(self), LevelsView(self)
        for v in (self.spectrum, self.gram, self.phase, self.levels):
            self.stack.addWidget(v)
            v.pointed.connect(lambda t: self.readout.setText(t))
        lay.addWidget(self.stack, 1)
        low = QHBoxLayout()
        low.setSpacing(6)
        self.size_box = self._combo(low, [(s, f"{s:,} points") for s in SIZES], self.size, lambda v: self._set("size", v), "Size")
        self.window_box = self._combo(low, WINDOWS, self.window, lambda v: self._set("window", v), "Window")
        self.average_box = self._combo(low, AVERAGES, self.average, lambda v: self._set("average", v), "Average")
        self.slope_box = self._combo(low, SLOPES, self.slope, lambda v: self._set("slope", v), "Slope")
        self.range_box = self._combo(low, RANGES, self.range, lambda v: self._set("range", v), "Range")
        self.btn_hold = QPushButton("Hold peaks")
        self.btn_freeze = QPushButton("Freeze")
        for b in (self.btn_hold, self.btn_freeze):
            b.setObjectName("segment")             # on or off, as the theme shows it
            b.setMinimumWidth(b.fontMetrics().horizontalAdvance(b.text()) + 28)
            b.setCheckable(True)
            b.setAutoDefault(False)
            low.addWidget(b)
        self.btn_hold.toggled.connect(self.set_hold)
        self.btn_freeze.toggled.connect(lambda on: setattr(self, "frozen", on))
        self.btn_ref = QToolButton()
        self.btn_ref.setText("Reference")
        self.btn_ref.setPopupMode(QToolButton.InstantPopup)
        self.btn_ref.setAccessibleName("Reference curve")
        m = QMenu(self.btn_ref)
        m.aboutToShow.connect(lambda: self._fill_reference(m))
        self.btn_ref.setMenu(m)
        low.addWidget(self.btn_ref)
        self.btn_levels = QPushButton("Start anew")
        self.btn_levels.setAutoDefault(False)
        self.btn_levels.clicked.connect(lambda: self.player.engine is not None and self.player.engine.meter_ctl(eng.LEVELS_ANEW, self.point))
        low.addWidget(self.btn_levels)
        low.addStretch(1)
        self.readout = QLabel("")
        self.readout.setProperty("dim", True)
        self.readout.setFont(font(10.5, mono=True))
        low.addWidget(self.readout)
        lay.addLayout(low)
        self._low = low
        self.status = QLabel("")
        self.status.setProperty("dim", True)
        lay.addWidget(self.status)
        self.referenceReady.connect(self._on_reference)
        self._timer = QTimer(self, interval=40, timeout=self._step)
        self._show_choices()
        access.make_keyboard(self)

    # ---- controls
    def _segments(self, row, items, choose, title):
        out = []
        for v, n in items:
            b = QPushButton(n)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setAccessibleName(f"{title}: {n}")
            b.clicked.connect(lambda _=False, v=v: choose(v))
            row.addWidget(b)
            out.append((v, b))
        return out

    def _combo(self, row, items, now, choose, name):
        c = QComboBox()
        c.setAccessibleName(name)
        for v, t in items:
            c.addItem(t, v)
        c.activated.connect(lambda i: choose(c.itemData(i)))
        row.addWidget(c)
        return c

    def _set(self, key, value):
        setattr(self, key, value)
        self.qs.setValue("music/ana_" + key, f"{value[0]},{value[1]}" if key == "range" else value)
        if key in ("chan", "size", "window"):
            self.spectrum.reset()
            self.gram.reset()
        if key == "slope":
            self.spectrum.hold = []
        self._show_choices()
        self.stack.currentWidget().update()

    def set_view(self, v: int):
        self.view = v
        self.qs.setValue("music/ana_view", v)
        self._show_choices()

    def set_point(self, v: int):
        self.point = v
        self.qs.setValue("music/ana_point", v)
        for w in (self.spectrum, self.gram, self.phase, self.levels):
            w.reset()
        self._show_choices()

    def set_hold(self, on: bool):
        self.holding = on
        self.spectrum.hold = []
        self.spectrum.update()

    def _show_choices(self):
        for v, b in self.view_buttons:
            b.setChecked(v == self.view)
        for v, b in self.point_buttons:
            b.setChecked(v == self.point)
        self.stack.setCurrentIndex(self.view)
        for box, v in ((self.chan_box, self.chan), (self.size_box, self.size), (self.window_box, self.window), (self.average_box, self.average),
                       (self.slope_box, self.slope), (self.range_box, self.range)):
            box.setCurrentIndex(max(0, box.findData(v)))
        spectral = self.view in (0, 1)
        for w in (self.size_box, self.window_box, self.range_box):
            w.setVisible(spectral)
        for w in (self.average_box, self.slope_box, self.btn_hold, self.btn_freeze, self.btn_ref):
            w.setVisible(self.view == 0)
        self.chan_box.setVisible(self.view in (0, 1))
        self.btn_levels.setVisible(self.view == 3)
        self.readout.setText("")
        self.status.setText({0: "Levels are those of sines: a full-scale sine reads 0 dB. The flat-top window reads tones exactly; Hann and "
                                "Blackman-Harris draw sharper lines.",
                             1: "Quiet is dark, loud is bright; it moves to the left.",
                             2: "The phase of the right side against the left, at each frequency; brighter where it's louder.",
                             3: "How often each level occurred since it started, in half-dB steps. Start anew clears only this."}[self.view])

    # ---- the reference
    def _fill_reference(self, m: QMenu):
        m.clear()
        m.addAction("A song or file…", self.load_reference)
        a = m.addAction("This curve as it is now")
        a.setEnabled(bool(self.spectrum.avg))
        a.triggered.connect(self.keep_curve)
        m.addSeparator()
        a = m.addAction("At the same loudness")
        a.setCheckable(True)
        a.setChecked(self.match)
        a.triggered.connect(lambda on: (setattr(self, "match", on), self.spectrum.update()))
        a = m.addAction("Without a reference")
        a.setEnabled(self.reference is not None)
        a.triggered.connect(lambda: self._on_reference(None, ""))

    def keep_curve(self):
        s = self.spectrum
        if not s.avg:
            return
        cols = len(s.avg)
        freqs = [LOW * math.exp(math.log(HIGH / LOW) * (c + .5) / cols) for c in range(cols)]
        self._on_reference((freqs, [10 * math.log10(v + 1e-30) for v in s.avg]), "the curve kept")

    def load_reference(self, path: str = ""):
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "A reference", os.path.expanduser("~"),
                                                  "Sound (" + " ".join("*." + x for x in sorted(paths.MUSIC_EXTS)) + ");;Everything (*)")
        if not path:
            return
        self.status.setText(f"Reading “{os.path.basename(path)}”…")
        threading.Thread(target=self._read_reference, args=(path,), daemon=True).start()

    def _read_reference(self, path: str):
        """The average spectrum of a whole file (at most 15 minutes of it), in this thread."""
        try:
            ff = str(paths.bin_dir() / "ffmpeg.exe")
            p = subprocess.run([ff, "-v", "error", "-nostdin", "-i", path, "-map", "a:0", "-t", "900", "-ac", "2", "-ar", "48000", "-f", "f32le", "-"],
                               capture_output=True, timeout=600, creationflags=0x08000000)
            raw = array("f")
            raw.frombytes(p.stdout[: len(p.stdout) // 8 * 8])
            n, cols = 16384, 1200
            acc, k = [0.0] * cols, 0
            for at in range(0, max(0, len(raw) // 2 - n), n // 2):
                got = eng.analyze_frames(raw[at * 2: (at + n) * 2], 48000, eng.BOTH, n, eng.HANN, False, cols, LOW, HIGH)
                if got:
                    k += 1
                    acc = [x + 10 ** (v / 10) for x, v in zip(acc, got[0])]
            if not k:
                raise ValueError("no sound in it")
            freqs = [LOW * math.exp(math.log(HIGH / LOW) * (c + .5) / cols) for c in range(cols)]
            self.referenceReady.emit((freqs, [10 * math.log10(x / k + 1e-30) for x in acc]), os.path.basename(path))
        except Exception as e:
            self.referenceReady.emit(None, f"!{e}")

    def _on_reference(self, curve, name: str):
        if curve is None:
            self.reference = None
            self.status.setText(f"The reference couldn't be read: {name[1:]}" if name.startswith("!") else "")
        else:
            self.reference = (curve[0], curve[1], name)
            self.status.setText(f"Reference: {name} (orange)")
        self.spectrum.update()

    def reference_shown(self, cols: int) -> list[float] | None:
        """The reference over these columns, with the slope, and at the same loudness as the curve if asked."""
        if self.reference is None or not cols:
            return None
        freqs, db, _ = self.reference
        out = []
        lf = [math.log(f) for f in freqs]
        j = 0
        for c in range(cols):
            f = math.log(LOW * math.exp(math.log(HIGH / LOW) * (c + .5) / cols))
            while j < len(lf) - 2 and lf[j + 1] < f:
                j += 1
            k = max(0.0, min(1.0, (f - lf[j]) / (lf[j + 1] - lf[j]))) if len(lf) > 1 else 0.0
            out.append(db[j] + (db[j + 1] - db[j]) * k if len(lf) > 1 else db[0])
        if self.match and self.spectrum.avg and len(self.spectrum.avg) == cols:
            band = [c for c in range(cols) if 100 <= LOW * math.exp(math.log(HIGH / LOW) * (c + .5) / cols) <= 10000]
            if band:
                now = 10 * math.log10(sum(self.spectrum.avg[c] for c in band) / len(band) + 1e-30)
                was = 10 * math.log10(sum(10 ** (out[c] / 10) for c in band) / len(band) + 1e-30)
                out = [v + now - was for v in out]
        return [v + self.spectrum.tilt(c) for c, v in enumerate(out)]

    # ---- reading
    def showEvent(self, e):
        super().showEvent(e)
        self._timer.start()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def _step(self):
        e = self.player.engine
        pl = self.player
        if e is None:
            return
        self._tick += 1
        live = pl.playing and not pl.paused
        if self.view == 0:
            if self.frozen or not live or (self.size >= 32768 and self._tick % 2):
                return
            r = self.spectrum.area()
            got = e.analyze(self.point, self.chan, self.size, self.window, False, max(16, int(r.width())), LOW, HIGH)
            if got:
                self.spectrum.feed(got[0], got[1] if self.chan == eng.PAIR else None)
        elif self.view == 1:
            if not live or (self.size >= 32768 and self._tick % 2):
                return
            chan = eng.BOTH if self.chan == eng.PAIR else self.chan
            got = e.analyze(self.point, chan, self.size, self.window, False, max(16, self.gram.rows()), LOW, HIGH)
            if got:
                self.gram.feed(got[0])
        elif self.view == 2:
            if not live:
                return
            r = self.phase.area()
            got = e.analyze(self.point, eng.PHASE, 8192, eng.HANN, False, max(16, int(r.width() / 2)), LOW, HIGH)
            o = e.meter(self.point)
            if got:
                self.phase.feed(got[0], got[1], e.scope(1024), o.corr)
        elif self._tick % 5 == 0:
            self.levels.feed(e.levels(self.point), e.meter(self.point))

    quitting = False

    def closeEvent(self, e):
        if self.quitting:
            self._timer.stop()
            e.accept()
            return
        self.hide()
        e.ignore()
