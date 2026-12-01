"""What the three looks are put together from: buttons, the seek bar with the sound's picture, spectrum, meters, lyrics, the way
of the sound, the switch between the looks."""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractSlider, QApplication, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QSizePolicy, QSlider, QStyle, QStyleOptionFocusRect,
                               QToolButton, QVBoxLayout, QWidget, QWidgetAction)

from .. import access, theme
from .player import ALL, OFF, ONE, MusicPlayer

GOLD, BLUE, GREY = "#ffd27a", "#6ea8ff", "#9a9aa3"
KIND_COLOR = {"same": GOLD, "changed": BLUE, "less": GREY, "idle": "#6c6c75"}
KIND_WORD = {"same": "untouched", "changed": "changed by you", "less": "made smaller", "idle": "does nothing now"}
SELECT = "#3a2419"
SELECT_TEXT = "#ff9a68"
GLYPHS = {"prev": "", "next": "", "heart": "", "heart_on": "", "lyrics": "", "eq": "", "note": "", "more": "",
          "search": "", "radio": "", "sort": "", "down": "", "up": "", "person": "", "album": "", "folder": ""}
theme.ICONS.update({k: v for k, v in GLYPHS.items() if k not in theme.ICONS})


def clock(t: float, tenths: bool = False) -> str:
    t = max(0.0, t or 0.0)
    h, m, s = int(t // 3600), int(t // 60 % 60), t % 60
    sec = f"{int(s * 10) / 10:04.1f}" if tenths else f"{int(s):02d}"
    return f"{h}:{m:02d}:{sec}" if h else f"{m}:{sec}"


def long_time(t: float) -> str:
    m = round((t or 0) / 60)
    return f"{m} minutes" if m < 90 and m != 1 else "1 minute" if m == 1 else f"{m // 60} h {m % 60:02d} min" if m < 6000 else f"{m // 1440} days"


def count(n: int, one: str, many: str = "") -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def button(name: str, tip: str, size: int = 38, glyph: int = 16, color: str = "", round_: bool = False) -> QToolButton:
    b = theme.icon_button(name, tip, glyph)
    b.setFixedSize(size, size)
    b.setAccessibleName(tip.split(" (")[0])
    b.setCursor(Qt.PointingHandCursor)
    if round_:
        b.setStyleSheet(f"QToolButton {{ background: {theme.ACCENT}; color: #141414; border: 0; border-radius: {size // 2}px; padding: 0; }}"
                        "QToolButton:hover { background: #ff8f5c; } QToolButton:pressed { background: #e86a30; }"
                        f"QToolButton:focus {{ border: 2px solid #ffffff; }}")
    elif color:
        b.setStyleSheet(f"QToolButton {{ color: {color}; border: 0; background: transparent; padding: 0; border-radius: {size // 2}px; }}"
                        "QToolButton:hover { background: rgba(255,255,255,30); } QToolButton:checked { color: #ff9a68; }"
                        "QToolButton:focus { border: 2px solid #ffffff; }")
    return b


def elide(text: str, f: QFont, w: float) -> str:
    return QFontMetricsF(f).elidedText(text, Qt.ElideRight, max(0.0, w))


def font(px: float, weight=QFont.Normal, mono: bool = False) -> QFont:
    f = QFont(QApplication.font())
    if mono:
        f.setFamilies(["Consolas", "Cascadia Mono", "Courier New"])
    f.setPixelSize(max(6, round(px)))
    f.setWeight(weight)
    return f


class Elided(QLabel):
    """A label that shortens its text instead of making the window wider."""

    def __init__(self, text="", px: float = 0, weight=QFont.Normal, color: str = ""):
        super().__init__(text)
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        if px:
            self.setFont(font(px, weight))
        self._color = color

    def minimumSizeHint(self):
        return QSize(20, super().minimumSizeHint().height())

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setFont(self.font())
        p.setPen(QColor(self._color or theme.TEXT))
        p.drawText(self.rect(), int(self.alignment() | Qt.AlignVCenter), elide(self.text(), self.font(), self.width()))

    def setText(self, t):
        super().setText(t)
        self.setToolTip(t if QFontMetricsF(self.font()).horizontalAdvance(t) > self.width() > 20 else "")


class Switch(QWidget):
    """Library | Studio | Stage"""
    chosen = Signal(int)

    def __init__(self, names, clear: bool = False, h: int = 28):
        super().__init__()
        self._clear = clear
        l = QHBoxLayout(self)
        l.setContentsMargins(3, 3, 3, 3)
        l.setSpacing(2)
        self.buttons = []
        for i, n in enumerate(names):
            b = QToolButton()
            b.setText(n)
            b.setCheckable(True)
            b.setFixedHeight(h)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(f"{n} look (Ctrl+Alt+{i + 1})")
            b.setAccessibleName(f"{n} look")
            b.setFocusPolicy(Qt.TabFocus)
            b.clicked.connect(lambda _=False, i=i: self.chosen.emit(i))
            self.buttons.append(b)
            l.addWidget(b)
        self.setFixedHeight(h + 6)
        r = h // 2
        self.setStyleSheet(f"QToolButton {{ border: 0; border-radius: {r}px; padding: 0 {r}px; font-weight: 600; font-size: 12px; color: {theme.TEXT}; background: transparent; }}"
                           f"QToolButton:hover {{ background: rgba(255,255,255,26); }} QToolButton:checked {{ background: {theme.ACCENT}; color: #141414; }}"
                           "QToolButton:focus { border: 2px solid #ffffff; }")

    def set(self, i: int):
        for k, b in enumerate(self.buttons):
            b.setChecked(k == i)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(255, 255, 255, 60) if self._clear else QColor(theme.BORDER), 1))
        p.setBrush(QColor(8, 9, 20, 190) if self._clear else QColor(theme.BG))
        r = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)


class Seek(QAbstractSlider):
    """The seek bar. With the picture of the sound if there's one."""
    sought = Signal(float)

    def __init__(self, wave: bool = False, height: int = 18, back: str = "#3a3a41"):
        super().__init__()
        self.setOrientation(Qt.Horizontal)
        self.setAccessibleName("Position")
        self.setFocusPolicy(Qt.TabFocus)
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setSingleStep(5000)
        self.setPageStep(30000)
        self.wave, self.back = wave, back
        self.data = b""
        self.dur = self.pos = 0.0
        self._hover: float | None = None
        self._drag: float | None = None
        self._grown = 0.0
        self.valueChanged.connect(lambda v: self._drag is None and self.sought.emit(v / 1000))

    def set_song(self, duration: float, data: bytes):
        self.dur, self.data = duration or 0.0, data if self.wave else b""
        self.blockSignals(True)
        self.setRange(0, max(1, int(self.dur * 1000)))
        self.blockSignals(False)
        self._grown = time.monotonic() if data else 0.0
        self.update()

    def set_pos(self, t: float):
        old, self.pos = self.pos, t
        if self._drag is None:
            if abs(t - old) * self.width() > .4 * max(.1, self.dur) or t < old:
                self.update()
            if not self.hasFocus() or abs(self.value() / 1000 - t) > 4:  # a screen reader would read every second
                self.blockSignals(True)
                self.setValue(int(t * 1000))
                self.blockSignals(False)

    def _at(self, x: float) -> float:
        return max(0.0, min(1.0, x / max(1, self.width()))) * self.dur

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.dur > 0:
            self._drag = self._at(e.position().x())
            self.update()

    def mouseMoveEvent(self, e):
        self._hover = e.position().x()
        if self._drag is not None:
            self._drag = self._at(self._hover)
        self.update()

    def mouseReleaseEvent(self, e):
        if self._drag is not None and e.button() == Qt.LeftButton:
            t, self._drag = self._drag, None
            self.pos = t
            self.sought.emit(t)
            self.update()

    def wheelEvent(self, e):
        if self.dur > 0:
            self.sought.emit(max(0.0, min(self.dur, self.pos + (5 if e.angleDelta().y() > 0 else -5))))

    def leaveEvent(self, e):
        self._hover = None
        self.update()

    def event(self, e):
        if e.type() == QEvent.ToolTip:
            return True
        return super().event(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        t = self.pos if self._drag is None else self._drag
        x = w * t / self.dur if self.dur > 0 else 0.0
        on, off = QColor(theme.ACCENT), QColor(self.back)
        if self.data:
            n = max(20, int(w // 4))
            bw = w / n
            for i in range(n):
                a, b = i * len(self.data) // n, max(i * len(self.data) // n + 1, (i + 1) * len(self.data) // n)
                v = max(self.data[a:b]) / 255
                bh = max(2.0, v * (h - 2))
                cx = i * bw + bw / 2
                p.fillRect(QRectF(cx - bw * .33, (h - bh) / 2, bw * .66, bh), on if cx <= x else off)
            p.fillRect(QRectF(x - 1, 0, 2, h), QColor("#ffffff"))
        else:
            r = QRectF(0, h / 2 - 2, w, 4)
            p.setPen(Qt.NoPen)
            p.setBrush(off)
            p.drawRoundedRect(r, 2, 2)
            if x > 0:
                p.setBrush(on)
                p.drawRoundedRect(QRectF(0, h / 2 - 2, x, 4), 2, 2)
            if self.dur > 0:
                k = 6.5 if self._hover is not None or self._drag is not None or self.hasFocus() else 5
                p.setBrush(QColor("#f4f4f6"))
                p.drawEllipse(QPointF(max(k, min(w - k, x)), h / 2), k, k)
        hx = self._hover if self._drag is None else x
        if hx is not None and self.dur > 0:
            text = clock(self._at(hx))
            f = font(11, mono=True)
            tw = QFontMetricsF(f).horizontalAdvance(text) + 10
            r = QRectF(max(0.0, min(w - tw, hx - tw / 2)), max(0.0, (h - 18) / 2), tw, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(10, 10, 14, 225))
            p.drawRoundedRect(r, 4, 4)
            p.setFont(f)
            p.setPen(QColor("#ffffff"))
            p.drawText(r, Qt.AlignCenter, text)
        if self.hasFocus() and self._hover is None:
            o = QStyleOptionFocusRect()
            o.initFrom(self)
            self.style().drawPrimitive(QStyle.PE_FrameFocusRect, o, p, self)


class Volume(QSlider):
    def __init__(self, player: MusicPlayer, width: int = 84):
        super().__init__(Qt.Horizontal)
        self.player = player
        self.setRange(0, 100)
        self.setFixedWidth(width)
        self.setAccessibleName("Music volume")
        self.setFocusPolicy(Qt.TabFocus)
        self.valueChanged.connect(lambda v: player.set_volume(v / 100))
        player.settingsChanged.connect(lambda k: k == "volume" and self.show_value())
        self.show_value()

    def show_value(self):
        self.blockSignals(True)
        self.setValue(0 if self.player.muted else round(self.player.volume * 100))
        self.blockSignals(False)
        self.setToolTip(f"Volume {self.value()} %")

    def wheelEvent(self, e):
        self.player.set_volume(self.player.volume + (.02 if e.angleDelta().y() > 0 else -.02))

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:  # to where it was clicked
            x = QStyle.sliderValueFromPosition(0, 100, int(e.position().x()), self.width())
            self.setValue(x)
        super().mousePressEvent(e)


class Spectrum(QWidget):
    """Bars over the octaves, with peaks that fall."""

    def __init__(self, player: MusicPlayer, bars: int = 48):
        super().__init__()
        self.player, self.n = player, bars
        self.setMinimumHeight(60)
        self.setAccessibleName("Spectrum")
        self.level = [0.0] * bars
        self.top = [0.0] * bars
        self._timer = QTimer(self, interval=33, timeout=self._step)
        self._quiet = 0

    def showEvent(self, e):
        self._timer.start()

    def hideEvent(self, e):
        self._timer.stop()

    def _step(self):
        e = self.player.engine
        got = e.spectrum(self.n) if e is not None and self.player.playing and not self.player.paused else None
        moving = False
        for i in range(self.n):
            v = max(0.0, min(1.0, (got[i] + 66 + i * 14 / self.n) / 66)) if got else 0.0
            self.level[i] = max(v, self.level[i] - .045)
            self.top[i] = max(self.level[i], self.top[i] - .010)
            moving = moving or self.top[i] > 0
        if moving or self._quiet < 2:
            self._quiet = 0 if moving else self._quiet + 1
            self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.setPen(QColor(theme.BORDER))
        for k in (1, 2, 3):
            p.drawLine(0, h * k // 4, w, h * k // 4)
        bw = w / self.n
        on = QColor(theme.ACCENT)
        for i in range(self.n):
            x, bh = i * bw + bw * .14, self.level[i] * (h - 4)
            p.fillRect(QRectF(x, h - bh, bw * .72, bh), on)
            if self.top[i] > .01:
                p.fillRect(QRectF(x, h - self.top[i] * (h - 4) - 2, bw * .72, 2), QColor("#ffffff"))


class Meters(QWidget):
    """Left and right, in dB, with RMS and the highest of the last second; below, how alike they are, and the sound's picture."""

    def __init__(self, player: MusicPlayer):
        super().__init__()
        self.player = player
        self.setFixedHeight(152)
        self.setAccessibleName("Levels")
        self.now, self.top, self.rms = [-90.0, -90.0], [-90.0, -90.0], [-90.0, -90.0]
        self.corr, self.dots = 0.0, []
        self._at = [0.0, 0.0]
        player.positionChanged.connect(self._step)
        self._timer = QTimer(self, interval=60, timeout=self._fall)

    def showEvent(self, e):
        self._timer.start()

    def hideEvent(self, e):
        self._timer.stop()

    def _step(self, *_):
        if not self.isVisible():
            return
        t = time.monotonic()
        for c in (0, 1):
            v = self.player.state.peak[c]
            db = 20 * math.log10(v) if v > 1e-5 else -90.0
            self.now[c] = max(db, self.now[c])
            v = self.player.state.rms[c]
            self.rms[c] += ((20 * math.log10(v) if v > 1e-5 else -90.0) - self.rms[c]) * .4
            if db >= self.top[c] or t - self._at[c] > 1.2:
                self.top[c], self._at[c] = db, t

    def _fall(self):
        for c in (0, 1):
            self.now[c] = max(-90.0, self.now[c] - 1.6)
        e = self.player.engine
        got = e.scope(512) if e is not None and self.player.playing and not self.player.paused else None
        self.dots = got or []
        if got:
            l, r = got[::2], got[1::2]
            a, b, x = sum(v * v for v in l), sum(v * v for v in r), sum(p * q for p, q in zip(l, r))
            self.corr += ((x / math.sqrt(a * b) if a * b > 1e-12 else 0.0) - self.corr) * .25
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        f = font(12, mono=True)
        p.setFont(f)
        pos = lambda db: max(0.0, min(1.0, (db + 60) / 60))
        for c in (0, 1):
            y = 4 + c * 22
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(QRectF(0, y, 14, 16), Qt.AlignVCenter, "LR"[c])
            r = QRectF(18, y + 2, max(10, self.width() - 18 - 52), 12)
            p.fillRect(r, QColor("#101012"))
            p.fillRect(QRectF(r.left(), r.top(), r.width() * pos(self.now[c]), 12), QColor(BLUE))
            if self.rms[c] > -60:
                p.fillRect(QRectF(r.left(), r.top() + 8, r.width() * pos(self.rms[c]), 4), QColor(255, 255, 255, 120))
            if self.top[c] > -60:
                p.fillRect(QRectF(r.left() + r.width() * pos(self.top[c]) - 2, r.top(), 2, 12), QColor("#ffffff"))
            p.setPen(QColor(theme.TEXT))
            p.drawText(QRectF(r.right(), y, 52, 16), Qt.AlignVCenter | Qt.AlignRight, f"{self.top[c]:.1f}" if self.top[c] > -89 else "–")
        # ---- below: the sound as a picture (up: the same in both, sideways: different), and numbers
        p.setRenderHint(QPainter.Antialiasing)
        box = QRectF(0, 52, 96, 96)
        p.fillRect(box, QColor("#101012"))
        p.setPen(QColor(255, 255, 255, 26))
        p.drawLine(box.topLeft(), box.bottomRight())
        p.drawLine(box.topRight(), box.bottomLeft())
        if self.dots:
            top = max(.08, max(abs(v) for v in self.dots))
            c0 = box.center()
            p.setClipRect(box)
            p.setPen(QPen(QColor(142, 166, 255, 150), 1.5))
            for k in range(0, len(self.dots), 2):
                l, r = self.dots[k] / top, self.dots[k + 1] / top
                p.drawPoint(QPointF(c0.x() + (r - l) * 32, c0.y() - (l + r) * 32))
            p.setClipping(False)
        x, w = 108.0, max(60.0, self.width() - 108.0)
        rows = (("Peak", f"{max(self.top):.1f} dB" if max(self.top) > -89 else "–"), ("RMS", f"{max(self.rms):.1f} dB" if max(self.rms) > -89 else "–"),
                ("Peak over RMS", f"{max(self.top) - max(self.rms):.1f} dB" if max(self.rms) > -80 else "–"))
        for k, (a, b) in enumerate(rows):
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(QRectF(x, 52 + k * 19, w, 18), Qt.AlignVCenter, a)
            p.setPen(QColor(theme.TEXT))
            p.drawText(QRectF(x, 52 + k * 19, w, 18), Qt.AlignVCenter | Qt.AlignRight, b)
        p.setPen(QColor(theme.TEXT_DIM))
        p.drawText(QRectF(x, 110, w, 16), Qt.AlignVCenter, "Left and right")
        p.drawText(QRectF(x, 110, w, 16), Qt.AlignVCenter | Qt.AlignRight, f"{self.corr:+.2f}")
        r = QRectF(x, 131, w, 8)
        p.fillRect(r, QColor("#101012"))
        m = r.center().x()
        e = m + self.corr * r.width() / 2
        p.fillRect(QRectF(min(m, e), r.top(), abs(e - m), 8), QColor(BLUE) if self.corr >= 0 else QColor("#e0605a"))
        p.fillRect(QRectF(m - .5, r.top() - 2, 1, 12), QColor(255, 255, 255, 120))


class PathView(QWidget):
    """The way of the sound, step by step."""

    def __init__(self, player: MusicPlayer, across: bool = False):
        super().__init__()
        self.player, self.across = player, across
        self.steps: list[tuple[str, str, str]] = []
        self._timer = QTimer(self, interval=500, timeout=self.refresh)
        player.songChanged.connect(self.refresh)
        player.settingsChanged.connect(lambda _k: self.refresh())
        if player.eq is not None:
            player.eq.changed.connect(self.refresh)
        self.refresh()

    def showEvent(self, e):
        self.refresh()
        self._timer.start()

    def hideEvent(self, e):
        self._timer.stop()

    def refresh(self):
        s = self.player.signal_path()
        if s != self.steps:
            self.steps = s
            self.setAccessibleName("Signal path: " + "; ".join(f"{a}, {b}, {KIND_WORD[k]}" for a, b, k in s) if s else "Signal path")
            self.updateGeometry()
            if not self.across:
                self.setMinimumHeight(max(1, len(s)) * 46 + 6)
            self.update()

    def sizeHint(self):
        return QSize(260, 52 if self.across else max(1, len(self.steps)) * 46 + 6)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bold, small = font(13, QFont.DemiBold), font(12)
        if not self.steps:
            p.setFont(small)
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(self.rect(), Qt.AlignCenter, "Nothing plays")
            return
        n = len(self.steps)
        for i, (a, b, k) in enumerate(self.steps):
            if self.across:
                w = self.width() / n
                x, y, tw = i * w, 4.0, w - 26
            else:
                x, y, tw = 2.0, i * 46 + 2.0, self.width() - 24
            p.setPen(Qt.NoPen)
            if not self.across and i + 1 < n:
                p.setBrush(QColor(theme.BORDER))
                p.drawRect(QRectF(x + 4, y + 14, 2, 36))
            p.setBrush(QColor(KIND_COLOR[k]))
            p.drawEllipse(QRectF(x, y + 4, 10, 10))
            p.setFont(bold)
            p.setPen(QColor(theme.TEXT))
            p.drawText(QRectF(x + 20, y, tw, 18), Qt.AlignVCenter, elide(a, bold, tw))
            p.setFont(small)
            p.setPen(QColor(theme.TEXT_DIM))
            t = b if k in ("same", "idle") and a != "Output" else f"{b}"
            p.drawText(QRectF(x + 20, y + 18, tw, 18), Qt.AlignVCenter, elide(t, small, tw))


class SignalButton(QToolButton):
    """The way of the sound in a few words; a click shows all of it."""

    def __init__(self, player: MusicPlayer):
        super().__init__()
        self.player = player
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setToolTip("The way of the sound")
        self._timer = QTimer(self, interval=700, timeout=self.refresh)
        player.songChanged.connect(self.refresh)
        player.stateChanged.connect(self.refresh)
        player.settingsChanged.connect(lambda _k: self.refresh())
        if player.eq is not None:
            player.eq.changed.connect(self.refresh)
        self.clicked.connect(self._show)
        self._kind = None
        self.refresh()
        if not self.text():
            self.hide()

    def showEvent(self, e):
        self._timer.start()

    def hideEvent(self, e):
        self._timer.stop()

    def refresh(self):
        text, kind = self.player.signal_word()
        if text != self.text():
            self.setText(text)
            self.setAccessibleName("Signal path: " + text)
            self.setVisible(bool(text))
        if kind != self._kind:
            self._kind = kind
            c = KIND_COLOR[kind]
            self.setStyleSheet(f"QToolButton {{ color: {c}; background: transparent; border: 1px solid {QColor(c).darker(210).name()}; border-radius: 4px; padding: 5px 9px; font-size: 12px; }}"
                               "QToolButton:hover { background: rgba(255,255,255,20); } QToolButton:focus { border-color: #ffffff; }")

    def _show(self):
        m = QMenu(self)
        box = QWidget()
        l = QVBoxLayout(box)
        l.setContentsMargins(16, 12, 16, 12)
        t = QLabel("The way of the sound")
        t.setFont(font(14, QFont.DemiBold))
        l.addWidget(t)
        v = PathView(self.player)
        v.setFixedWidth(330)
        v.refresh()
        l.addWidget(v)
        key = QLabel("  ".join(f'<span style="color:{KIND_COLOR[k]}">●</span> {KIND_WORD[k]}' for k in ("same", "changed", "less")))
        key.setFont(font(11))
        l.addWidget(key)
        a = QWidgetAction(m)
        a.setDefaultWidget(box)
        m.addAction(a)
        box.adjustSize()
        m.popup(self.mapToGlobal(QPoint(0, -box.sizeHint().height() - 12)))


class LyricsView(QWidget):
    """The lyrics, the line that's sung in the middle. A click on a line goes there."""
    sought = Signal(float)

    def __init__(self, player: MusicPlayer, size: float = 25, stage: bool = False):
        super().__init__()
        self.player, self.size, self.stage = player, size, stage
        self.setAccessibleName("Lyrics")
        self.setMouseTracking(True)
        self._y = self._to = 0.0
        self._rows: list[tuple[float, float, list[str]]] = []
        self._width = 0
        self._line = -2
        self._hover = -1
        self._hand = 0.0
        self._anim = QTimer(self, interval=16, timeout=self._step)
        player.lyricsChanged.connect(self._new)
        player.positionChanged.connect(self._on_pos)
        self._new()

    def _new(self):
        self._width, self._line, self._y, self._to, self._hand = 0, -2, 0.0, 0.0, 0.0
        lines = self.player.lyrics.lines
        self.setAccessibleDescription(" / ".join(x.text for x in lines)[:4000])
        self._on_pos(self.player.pos)
        self._y = self._to
        self.update()

    def _font(self, now: bool) -> QFont:
        return font(self.size * (1.22 if now and self.player.lyrics.timed else 1.0), QFont.Bold if now and self.player.lyrics.timed else QFont.DemiBold)

    def _wrap(self, text: str, f: QFont, w: float) -> list[str]:
        if not text:
            return [""]
        fm, out, line = QFontMetricsF(f), [], ""
        for word in text.split(" "):
            t = f"{line} {word}" if line else word
            if line and fm.horizontalAdvance(t) > w:
                out.append(line)
                line = word
            else:
                line = t
        return out + [line]

    def _layout(self):
        if self._width == self.width() and len(self._rows) == len(self.player.lyrics.lines):
            return
        self._width = self.width()
        self._rows, y = [], 0.0
        f = self._font(True)
        lh = QFontMetricsF(f).height() * 1.04
        for x in self.player.lyrics.lines:
            parts = self._wrap(x.text, f, max(60, self.width() - 12))
            h = lh * len(parts) if x.text else lh * .6
            self._rows.append((y, h, parts))
            y += h + self.size * .42
        self._all = y

    _all = 0.0

    def _on_pos(self, t):
        if not self.player.lyrics.timed:
            return
        i = self.player.lyrics.index(t)
        if i != self._line:
            self._line = i
            self._layout()
            if 0 <= i < len(self._rows) and time.monotonic() - self._hand > 4:
                y, h, _ = self._rows[i]
                self._to = y + h / 2
            elif i < 0 and time.monotonic() - self._hand > 4:
                self._to = self._rows[0][1] / 2 if self._rows else 0.0
            if access.calm():
                self._y = self._to
            elif self.isVisible():
                self._anim.start()
            self.update()
        elif self.isVisible() and 0 <= i < len(self.player.lyrics.lines) and self.player.lyrics.lines[i].words:
            self.update()

    def _step(self):
        d = self._to - self._y
        self._y += d * .14
        if abs(d) < .4:
            self._y = self._to
            self._anim.stop()
        self.update()

    def showEvent(self, e):
        self._line = -2
        self._on_pos(self.player.pos)
        self._y = self._to

    def resizeEvent(self, e):
        self._width = 0
        self._line = -2
        self._on_pos(self.player.pos)
        self._y = self._to

    def wheelEvent(self, e):
        self._layout()
        self._hand = time.monotonic()
        lo, hi = (0.0, self._all) if self.player.lyrics.timed else (0.0, max(0.0, self._all - self.height()))
        self._to = max(lo, min(hi, self._to - e.angleDelta().y() * .6))
        self._anim.start()

    def _top(self) -> float:
        return self.height() * (.5 if self.player.lyrics.timed else 0.0) - self._y

    def _hit(self, y: float) -> int:
        self._layout()
        top = self._top()
        return next((i for i, (a, h, _) in enumerate(self._rows) if a + top <= y <= a + top + h), -1)

    def mouseMoveEvent(self, e):
        i = self._hit(e.position().y()) if self.player.lyrics.timed else -1
        if i != self._hover:
            self._hover = i
            self.setCursor(Qt.PointingHandCursor if i >= 0 else Qt.ArrowCursor)
            self.update()

    def leaveEvent(self, e):
        self._hover = -1
        self.update()

    def mouseReleaseEvent(self, e):
        i = self._hit(e.position().y()) if self.player.lyrics.timed and e.button() == Qt.LeftButton else -1
        if i >= 0:
            self._hand = 0.0
            self.sought.emit(self.player.lyrics.lines[i].at)
        else:
            e.ignore()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.TextAntialiasing)
        ly = self.player.lyrics
        if not ly:
            if not self.stage:
                p.setFont(font(15))
                p.setPen(QColor(255, 255, 255, 150))
                p.drawText(self.rect(), Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWordWrap, "No lyrics here.\n\nPut an .lrc or .txt file with the song's name beside it, or have them in its tags." if self.player.now() else "")
            return
        self._layout()
        top, h = self._top(), self.height()
        align = Qt.AlignHCenter if self.stage else Qt.AlignLeft
        for i, (y, rh, parts) in enumerate(self._rows):
            y += top
            if y + rh < 0 or y > h:
                continue
            now = ly.timed and i == self._line
            f = self._font(now)
            lh = QFontMetricsF(self._font(True)).height() * 1.04
            far = abs(i - self._line) if ly.timed else 0
            fade = min(1.0, min(y + rh / 2, h - y - rh / 2) / 60) if h > 160 else 1.0
            a = (255 if now else 190 if far < 2 else 150 if far < 4 else 115) if ly.timed else 225
            if i == self._hover:
                a = 255
            c = QColor(255, 255, 255, max(0, int(a * max(0.0, fade))))
            p.setFont(f)
            words = ly.lines[i].words if now else []
            sung = 1.0
            if words:  # how much of the line has been sung
                t = self.player.pos
                done = sum(len(w) for at, w in words if at <= t)
                last = max((k for k, (at, _) in enumerate(words) if at <= t), default=-1)
                if 0 <= last < len(words) - 1:
                    done -= len(words[last][1]) * (1 - min(1.0, (t - words[last][0]) / max(.05, words[last + 1][0] - words[last][0])))
                sung = done / max(1, sum(len(w) for _, w in words))
            total = max(1, sum(len(x) for x in parts))
            passed = 0
            for k, part in enumerate(parts):
                r = QRectF(0, y + k * lh, self.width(), lh)
                if self.stage:
                    p.setPen(QColor(0, 0, 0, int(c.alpha() * .75)))
                    p.drawText(r.translated(0, 2), int(align | Qt.AlignVCenter), part)
                if not words:
                    p.setPen(c)
                    p.drawText(r, int(align | Qt.AlignVCenter), part)
                else:
                    p.setPen(QColor(255, 255, 255, int(c.alpha() * .5)))
                    p.drawText(r, int(align | Qt.AlignVCenter), part)
                    frac = max(0.0, min(1.0, (sung * total - passed) / max(1, len(part))))
                    tw = QFontMetricsF(f).horizontalAdvance(part)
                    x0 = (self.width() - tw) / 2 if self.stage else 0
                    if frac > 0:
                        p.save()
                        p.setClipRect(QRectF(x0 - 4, r.top(), tw * frac + 4, lh))
                        p.setPen(QColor(255, 178, 138, c.alpha()) if frac < 1 else c)
                        p.drawText(r, int(align | Qt.AlignVCenter), part)
                        p.restore()
                passed += len(part) + 1


class CoverView(QWidget):
    """A cover, as large as there's room."""
    clicked = Signal()

    def __init__(self, covers, size: int = 0, radius: int = 5, shadow: bool = False):
        super().__init__()
        self.covers, self.radius, self.shadow = covers, radius, shadow
        self.name = self.title = self.artist = ""
        self._fixed = size
        self._drawn: QPixmap | None = None
        if size:
            self.setFixedSize(size, size)
        covers.ready.connect(self._ready)

    def set(self, name: str, title: str, artist: str):
        if (name, title, artist) != (self.name, self.title, self.artist):
            self.name, self.title, self.artist, self._drawn = name, title, artist, None
            self.setAccessibleName(f"Cover of {title}" if title else "Cover")
            self.update()

    def _ready(self, name):
        if name == self.name:
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        s = min(self.width(), self.height())
        r = QRectF((self.width() - s) / 2, (self.height() - s) / 2, s, s)
        big = s * self.devicePixelRatioF() > 380
        pm = self.covers.get(self.name, 1200 if big else 360) or (self.covers.get(self.name, 360) if big else None)
        if pm is None:
            from .covers import drawn
            if self._drawn is None or self._drawn.width() < s:
                self._drawn = drawn(self.title, self.artist, int(max(s, 120)))
            pm = self._drawn
        path = QPainterPath()
        path.addRoundedRect(r, self.radius, self.radius)
        p.setClipPath(path)
        p.drawPixmap(r, pm, QRectF(pm.rect()))


def context_menu(page, rows, parent: QWidget, at: QPoint, extra=None) -> QMenu | None:
    """What can be done with songs, the same everywhere."""
    if not rows:
        return None
    pl = page.player
    m = QMenu(parent)
    m.addAction("Play", lambda: page.play(rows, 0))
    m.addAction("Play next", lambda: pl.add(rows, True))
    m.addAction("Add to the queue", lambda: pl.add(rows))
    sub = m.addMenu("Add to playlist")
    sub.addAction("New playlist…", lambda: page.new_playlist([r.uid for r in rows]))
    lists = [(i, n) for i, n, rule in page.lib.playlists() if not rule]
    if lists:
        sub.addSeparator()
    for pid, name in lists[:40]:
        sub.addAction(name.replace("&", "&&"), lambda pid=pid: page.add_to_playlist(pid, rows))
    m.addSeparator()
    fav = all(r.fav for r in rows)
    m.addAction("Not a favourite any more" if fav else "Favourite", lambda: pl.favourite(rows, not fav))
    rate = m.addMenu("Rating")
    for k in range(6):
        a = rate.addAction("None" if not k else count(k, "star"), lambda k=k: pl.rate(rows, k))
        a.setCheckable(True)
        a.setChecked(all((r.rating or 0) == k for r in rows))
    r = rows[0]
    m.addSeparator()
    if r.album_id:
        m.addAction("Go to the album", lambda: page.go("album", r.album_id))
    if r.artist and r.album_id is not None:
        m.addAction("Go to the artist", lambda: page.go("artist", r.artist))
    m.addAction("Show in the folder", lambda: page.show_file(r.path))
    m.addAction("Properties…", lambda: page.properties(r))
    if extra:
        m.addSeparator()
        extra(m)
    m.popup(at)
    return m


class ScanBar(QWidget):
    """What a scan is doing, and a button to stop it. Only for one that takes a while: most are over at once."""

    def __init__(self, page, stage: bool = False):
        super().__init__()
        self.page = page
        self.text = Elided("", 13, QFont.Normal, "#d4d7e6" if stage else theme.TEXT_DIM)
        self.stop = QPushButton("Stop")
        self.stop.setAccessibleName("Stop looking for music")
        self.stop.clicked.connect(page.stop_scan)
        l = QHBoxLayout(self)
        l.setContentsMargins(20, 4, 20, 8) if not stage else l.setContentsMargins(16, 6, 8, 6)
        l.setSpacing(10)
        l.addWidget(self.text, 1)
        l.addWidget(self.stop)
        if stage:
            self.setObjectName("stageScan")
            self.setAttribute(Qt.WA_StyledBackground)
            self.setStyleSheet("QWidget#stageScan { background: rgba(8,9,20,205); border: 1px solid rgba(255,255,255,26); border-radius: 10px; }")
        page.scanChanged.connect(self.refresh)
        self.hide()
        self.refresh()

    def refresh(self):
        text = self.page.scan_text if self.page.scan_seen else ""
        self.text.setText(text)
        self.setVisible(bool(text))


class Welcome(QWidget):
    """Instead of music, as long as there's none."""

    def __init__(self, page, stage: bool = False):
        super().__init__()
        self.page = page
        self.title = QLabel("Find your music")
        self.title.setObjectName("welcomeTitle")
        self.title.setAlignment(Qt.AlignCenter)
        self.info = QLabel("Lyrelight can look through this PC, or only the folders you choose.")
        self.note = QLabel("It only reads; nothing is changed, moved or uploaded.")
        for x in (self.info, self.note):
            x.setAlignment(Qt.AlignCenter)
            x.setWordWrap(True)
            x.setProperty("dim", True)
        self.pc, self.folder = QPushButton("Scan this PC"), QPushButton("Choose a folder…")
        self.pc.setProperty("accent", True)
        self.pc.clicked.connect(page.scan_pc)
        self.folder.clicked.connect(page.add_folder)
        row = QHBoxLayout()
        row.addStretch(1)
        for b in (self.pc, self.folder):
            b.setObjectName("welcomeButton")
            row.addWidget(b)
        row.addStretch(1)
        l = QVBoxLayout(self)
        l.setContentsMargins(24, 24, 24, 24)
        l.setSpacing(10)
        l.addStretch(2)
        l.addWidget(self.title)
        l.addWidget(self.info)
        l.addSpacing(8)
        l.addLayout(row)
        l.addSpacing(6)
        l.addWidget(self.note)
        l.addStretch(3)
        if stage:
            self.setObjectName("stageWelcome")
            self.setAttribute(Qt.WA_StyledBackground)
            self.setStyleSheet("QWidget#stageWelcome { background: rgba(8,9,20,215); border: 1px solid rgba(255,255,255,26); border-radius: 14px; } QLabel { background: transparent; }")
        page.scanChanged.connect(self.refresh)
        self.refresh()

    def refresh(self):
        busy = self.page.scanning
        self.title.setText("Looking for music…" if busy else "Find your music")
        for x in (self.info, self.pc, self.folder, self.note):
            x.setVisible(not busy)


class MusicBar(QFrame):
    """The bar at the bottom. The same controls in the same order in every look."""

    def __init__(self, page, style: str):
        super().__init__()
        self.page, pl = page, page.player
        self.player, self.style_ = pl, style
        self.setObjectName("musicBar")
        stage = style == "stage"
        bg = "rgba(6,7,16,214)" if stage else theme.PANEL
        self.setStyleSheet(f"QFrame#musicBar {{ background: {bg}; border-top: 1px solid {'rgba(255,255,255,24)' if stage else theme.BORDER}; }}")
        c = "#f2f3f8" if stage else theme.TEXT
        dim = "#c3c7da" if stage else theme.TEXT_DIM
        self.cover = CoverView(page.covers, 56 if style != "studio" else 42)
        self.cover.setCursor(Qt.PointingHandCursor)
        self.cover.setToolTip("Now playing")
        self.cover.clicked.connect(page.toggle_now)
        self.title, self.artist = Elided("", 14, QFont.DemiBold, c), Elided("", 12.5, QFont.Normal, dim)
        self.fav = button("heart", "Favourite", 38, 16, c)
        self.fav.setCheckable(True)
        self.fav.clicked.connect(self._on_fav)
        self.shuffle = button("shuffle", "Shuffle (Ctrl+Shift+H)", 38, 15, dim)
        self.shuffle.setCheckable(True)
        self.shuffle.clicked.connect(lambda on: pl.set_shuffle(on))
        self.prev = button("prev", "Previous song (Shift+P)", 38, 16, c)
        self.prev.clicked.connect(pl.previous)
        self.playb = button("play", "Play (Space)", 44, 18, round_=True)
        self.playb.clicked.connect(pl.toggle)
        self.nextb = button("next", "Next song (Shift+N)", 38, 16, c)
        self.nextb.clicked.connect(pl.next)
        self.rep = button("repeat", "Repeat", 38, 15, dim)
        self.rep.setCheckable(True)
        self.rep.clicked.connect(self._on_repeat)
        self.seek = Seek(wave=style == "studio", height=40 if style == "studio" else 18, back="#55555e" if style == "studio" else "#3a3a41")
        self.seek.sought.connect(pl.seek)
        f = font(12, mono=True)
        self.t0, self.t1 = QLabel("0:00"), QLabel("0:00")
        for t in (self.t0, self.t1):
            t.setFont(f)
            t.setStyleSheet(f"color: {dim}; background: transparent;")
            t.setMinimumWidth(QFontMetricsF(f).horizontalAdvance("00:00.0" if style == "studio" else "0:00") + 4)
        self.t0.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.signal = SignalButton(pl)
        self.lyr = button("lyrics", "Lyrics (Ctrl+L)", 38, 16, c)
        self.lyr.clicked.connect(page.toggle_lyrics)
        self.queue = button("playlist", "Queue (Q)", 38, 16, c)
        self.queue.setCheckable(True)
        self.queue.clicked.connect(page.toggle_queue)
        self.eq = button("eq", "Equalizer (Shift+E) and sound", 38, 16, c)
        self.eq.clicked.connect(lambda: page.sound_menu(self.eq))
        self.fx = button("enhance", "Enhancements (E)", 38, 16, c)
        self.fx.setCheckable(True)
        self.fx.clicked.connect(page.toggle_fx)
        self.vol = button("volume", "Mute (M)", 38, 16, c)
        self.vol.clicked.connect(lambda: pl.set_muted(not pl.muted))
        self.slider = Volume(pl, 84)
        self.mini = button("mini", "Mini player (W)", 38, 16, c)
        self.mini.clicked.connect(page.miniRequested)
        self.full = button("fullscreen", "Full screen (F)", 38, 16, c)
        self.full.clicked.connect(page.fullRequested)

        def row(*w):
            l = QHBoxLayout()
            l.setSpacing(4)
            for x in w:
                if isinstance(x, int):
                    l.addSpacing(x)
                elif x == "stretch":
                    l.addStretch(1)
                else:
                    l.addWidget(x)
            return l
        names = QVBoxLayout()
        names.setSpacing(1)
        names.addStretch(1)
        names.addWidget(self.title)
        names.addWidget(self.artist)
        names.addStretch(1)
        left = QHBoxLayout()
        left.setSpacing(11)
        left.addWidget(self.cover)
        left.addLayout(names, 1)
        left.addWidget(self.fav)
        mid = row(self.shuffle, self.prev, self.playb, self.nextb, self.rep)
        right = row(self.signal, 6, self.lyr, self.queue, self.fx, self.eq, self.vol, self.slider, 4, self.mini, self.full)
        self.leftw, self.rightw = QWidget(), QWidget()
        for w, l in ((self.leftw, left), (self.rightw, right)):
            l.setContentsMargins(0, 0, 0, 0)
            w.setLayout(l)
        if style == "studio":
            o = QVBoxLayout(self)
            o.setContentsMargins(14, 8, 14, 8)
            o.setSpacing(6)
            o.addLayout(row(self.t0, 6, self.seek, 6, self.t1))
            b = QHBoxLayout()
            self.leftw.setMaximumWidth(300)
            b.addWidget(self.leftw, 2)
            b.addStretch(1)
            b.addLayout(mid)
            b.addStretch(1)
            b.addWidget(self.rightw)
            o.addLayout(b)
        else:
            o = QHBoxLayout(self)
            o.setContentsMargins(16, 10, 16, 10)
            o.setSpacing(18)
            o.addWidget(self.leftw, 3)
            c_ = QVBoxLayout()
            c_.setSpacing(3)
            cm = row("stretch", self.shuffle, self.prev, self.playb, self.nextb, self.rep, "stretch")
            c_.addLayout(cm)
            c_.addLayout(row(self.t0, 4, self.seek, 4, self.t1))
            o.addLayout(c_, 5)
            o.addWidget(self.rightw, 4, Qt.AlignRight)
        pl.songChanged.connect(self.refresh)
        pl.stateChanged.connect(self.refresh)
        pl.ratingChanged.connect(self.refresh)
        pl.settingsChanged.connect(self._settings)
        pl.positionChanged.connect(self._pos)
        pl.waveChanged.connect(self.refresh)
        page.covers.ready.connect(lambda _n: None)
        self.refresh()
        self._settings("")

    def minimumSizeHint(self):
        return QSize(520, super().minimumSizeHint().height())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        w = self.width()
        for wid, need in ((self.signal, 1160), (self.slider, 1020), (self.lyr, 800), (self.eq, 740), (self.fx, 600), (self.vol, 640), (self.fav, 820), (self.shuffle, 720), (self.rep, 720)):
            show = w >= need and not (wid is self.signal and not self.signal.text())
            if wid.isVisibleTo(self) != show:
                wid.setVisible(show)
        self.leftw.setMinimumWidth(150 if w > 700 else 110)

    def _on_fav(self, on):
        r = self.player.now()
        if r is not None:
            self.player.favourite([r], on)

    def _on_repeat(self):
        k = {OFF: ALL, ALL: ONE, ONE: OFF}[self.player.queue.repeat]
        self.player.set_repeat(k)

    def _settings(self, _k):
        pl = self.player
        self.fx.setChecked(bool(pl.fx.active()))
        self.shuffle.setChecked(pl.queue.shuffle)
        k = pl.queue.repeat
        self.rep.setChecked(k != OFF)
        theme.set_button_icon(self.rep, "repeat_one" if k == ONE else "repeat")
        self.rep.setToolTip({OFF: "Repeat: off", ALL: "Repeat: all", ONE: "Repeat: this song"}[k])
        theme.set_button_icon(self.vol, "mute" if pl.muted or not pl.volume else "volume")

    def refresh(self):
        pl, r = self.player, self.player.now()
        self.title.setText(r.title if r else "Nothing plays")
        self.artist.setText(r.artist or r.album if r else "")
        self.cover.set(r.cover if r else "", r.album or r.title if r else "", r.artist if r else "")
        theme.set_button_icon(self.playb, "pause" if pl.playing and not pl.paused else "play")
        self.playb.setToolTip("Pause (Space)" if pl.playing and not pl.paused else "Play (Space)")
        self.playb.setAccessibleName("Pause" if pl.playing and not pl.paused else "Play")
        self.fav.setChecked(bool(r and r.fav))
        theme.set_button_icon(self.fav, "heart_on" if r and r.fav else "heart")
        for b in (self.fav, self.prev, self.nextb):
            b.setEnabled(r is not None)
        self.playb.setEnabled(bool(pl.queue.items))
        self.seek.set_song(pl.duration, self.page.wave if self.seek.wave else b"")
        self.t1.setText(clock(pl.duration, self.style_ == "studio"))
        self._pos(pl.pos)
        self.signal.refresh()

    def _pos(self, t):
        if self.isVisible():
            self.seek.set_pos(t)
            s = clock(t, self.style_ == "studio")
            if s != self.t0.text():
                self.t0.setText(s)

    def showEvent(self, e):
        self._pos(self.player.pos)
