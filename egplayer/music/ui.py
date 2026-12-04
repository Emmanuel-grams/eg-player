"""What the three looks are put together from: buttons, the seek bar with the sound's picture, spectrum, meters, lyrics, the way
of the sound, the switch between the looks."""
from __future__ import annotations

import math
import os
import time

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (QAbstractSlider, QApplication, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QSizePolicy, QSlider, QStyle, QStyleOptionFocusRect,
                               QToolButton, QVBoxLayout, QWidget, QWidgetAction)

from .. import access, theme
from .player import ALL, OFF, ONE, MusicPlayer

GOLD, BLUE, GREY = "#ffd27a", "#6ea8ff", "#9a9aa3"
_KIND = {"same": (GOLD, "#8a5d00"), "changed": (BLUE, "#1a5fc2"), "less": (GREY, "#62626c"), "idle": ("#6c6c75", "#8a8a94")}


def kind_colour(kind: str) -> str:
    """The colour of what a step of the sound's way does: untouched gold, changed blue, made smaller grey"""
    return theme.pick(*_KIND[kind])
KIND_WORD = {"same": "untouched", "changed": "changed by you", "less": "made smaller", "idle": "does nothing now"}
GLYPHS = {"prev": "", "next": "", "heart": "", "heart_on": "", "lyrics": "", "eq": "", "note": "", "more": "",
          "search": "", "radio": "", "sort": "", "down": "", "up": "", "person": "", "album": "", "folder": "",
          "right": "", "blocked": ""}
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


def button(name: str, tip: str, size: int = 38, glyph: int = 16, color="", round_: bool = False, over: bool = False) -> QToolButton:
    """A round button with a sign. color: as theme.colour() takes it; a value ("#…") means it's over a picture, which stays dark
    in every look; over: the same for the round accent button."""
    b = theme.icon_button(name, tip, glyph)
    b.setFixedSize(size, size)
    b.setAccessibleName(tip.split(" (")[0])
    b.setCursor(Qt.PointingHandCursor)
    if round_:
        theme.styled(b, lambda: f"QToolButton {{ background: {theme.ACCENT}; color: {theme.ON_ACCENT}; border: 0; border-radius: {size // 2}px; padding: 0; }}"
                                f"QToolButton:hover {{ background: {theme.ACCENT_HOVER}; }} QToolButton:pressed {{ background: {theme.ACCENT_DOWN}; }}"
                                f"QToolButton:focus {{ border: 2px solid {'#ffffff' if over or theme.dark() else theme.FOCUS}; }}")
    elif color:
        clear = theme.fixed(color)
        theme.styled(b, lambda: f"QToolButton {{ color: {theme.colour(color)}; border: 0; background: transparent; padding: 0; border-radius: {size // 2}px; }}"
                                f"QToolButton:hover {{ background: {'rgba(255,255,255,30)' if clear or theme.dark() else theme.HOVER}; }}"
                                f"QToolButton:checked {{ color: {'#ff9a68' if clear else theme.SELECT_TEXT}; }}"
                                f"QToolButton:focus {{ border: 2px solid {'#ffffff' if clear or theme.dark() else theme.FOCUS}; }}")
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
        p.setPen(QColor(theme.colour(self._color) or theme.TEXT))
        p.drawText(self.rect(), int(self.alignment() | Qt.AlignVCenter), elide(self.text(), self.font(), self.width()))

    def setText(self, t):
        super().setText(t)
        self.setToolTip(t if QFontMetricsF(self.font()).horizontalAdvance(t) > self.width() > 20 else "")


class Link(Elided):
    """A name that goes somewhere when it's clicked (the song in the look that's open, its artist), underlined under the mouse;
    a right-click asks for its menu. Enter or Space, with the keyboard."""
    clicked = Signal()
    menuWanted = Signal(QPoint)

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._on, self._hot, self._tip = False, False, ""
        self.setFocusPolicy(Qt.TabFocus)
        self.setAttribute(Qt.WA_Hover)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda at: self._on and self.menuWanted.emit(self.mapToGlobal(at)))

    def set_link(self, on: bool, tip: str = ""):
        """Whether it goes anywhere now, and where, in words"""
        self._on, self._tip = bool(on), tip
        self.setCursor(Qt.PointingHandCursor if on else Qt.ArrowCursor)
        self.setAccessibleDescription(tip if on else "")
        self.setText(self.text())

    def setText(self, t):
        super().setText(t)
        full = QFontMetricsF(self.font()).horizontalAdvance(t) > self.width() > 20
        self.setToolTip("\n".join(x for x in ((t if full else ""), self._tip if getattr(self, "_on", False) else "") if x))

    def enterEvent(self, e):
        self._hot = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hot = False
        self.update()
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self._on and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def keyPressEvent(self, e):
        if self._on and e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit()
            return
        super().keyPressEvent(e)

    def focusInEvent(self, e):
        self.update()
        super().focusInEvent(e)

    def focusOutEvent(self, e):
        self.update()
        super().focusOutEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        f = QFont(self.font())
        f.setUnderline(self._on and (self._hot or self.hasFocus()))
        p.setFont(f)
        p.setPen(QColor(theme.colour(self._color) or theme.TEXT))
        p.drawText(self.rect(), int(self.alignment() | Qt.AlignVCenter), elide(self.text(), f, self.width()))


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
        dark = lambda: clear or theme.dark()      # noqa: E731
        theme.styled(self, lambda: f"QToolButton {{ border: 0; border-radius: {r}px; padding: 0 {r}px; font-weight: 600; font-size: 12px; color: {'#d8d8dc' if clear and not theme.HIGH else theme.TEXT}; background: transparent; }}"
                                   f"QToolButton:hover {{ background: {'rgba(255,255,255,26)' if dark() else theme.HOVER}; }} QToolButton:checked {{ background: {theme.ACCENT}; color: {theme.ON_ACCENT}; }}"
                                   f"QToolButton:focus {{ border: 2px solid {'#ffffff' if dark() else theme.FOCUS}; }}")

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
        self._shown = 0.0                   # where the playhead was last asked to be painted
        self._hover: float | None = None
        self._drag: float | None = None
        self._grown = 0.0
        self._bars: tuple | None = None
        self.valueChanged.connect(lambda v: self._drag is None and self.sought.emit(v / 1000))

    def set_song(self, duration: float, data: bytes):
        self.dur, self.data = duration or 0.0, data if self.wave else b""
        self.blockSignals(True)
        self.setRange(0, max(1, int(self.dur * 1000)))
        self.blockSignals(False)
        self._grown = time.monotonic() if data else 0.0
        self.update()

    def sliderChange(self, change):
        """The value is set as the song plays, thirty times a second: set_pos says what to paint again, not this"""
        if change != QAbstractSlider.SliderChange.SliderValueChange:
            super().sliderChange(change)

    def set_pos(self, t: float):
        """Painted again once the playhead has moved .4 px from where it was last painted. Measured from the last set
        position instead, a long song never moved: thirty steps a second are each far less than .4 px."""
        self.pos = t
        if self._drag is None:
            if abs(t - self._shown) * self.width() > .4 * max(.1, self.dur) or t < self._shown:
                self._moved(self._shown, t)
            if not self.hasFocus() or abs(self.value() / 1000 - t) > 4:  # a screen reader would read every second
                self.blockSignals(True)
                self.setValue(int(t * 1000))
                self.blockSignals(False)

    def _moved(self, a: float, b: float):
        """Only the strip the playhead, the knob or a bar's colour changed in is painted again, not the whole bar and what's
        under it"""
        self._shown = b
        if self.dur <= 0:
            self.update()
            return
        k = self.width() / self.dur
        x0, x1 = sorted((a * k, b * k))
        self.update(int(x0) - 9, 0, int(x1 - x0) + 20, self.height())

    def _bar_pictures(self, w: int, h: int, on: QColor, off: QColor):
        """The sound's picture, played and not, drawn once for a size and colours (it was drawn bar by bar, each time)"""
        dpr = self.devicePixelRatioF()
        key = (w, h, dpr, on.rgba(), off.rgba())
        c = self._bars
        if c is not None and c[0] == key and c[1] is self.data:
            return c[2], c[3], c[4]
        pics = []
        n = max(20, int(w // 4))
        bw = w / n
        tops = []
        for i in range(n):
            a, b = i * len(self.data) // n, max(i * len(self.data) // n + 1, (i + 1) * len(self.data) // n)
            tops.append(max(self.data[a:b]) / 255)
        for colour in (on, off):
            pm = QPixmap(max(1, round(w * dpr)), max(1, round(h * dpr)))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.transparent)
            q = QPainter(pm)
            q.setRenderHint(QPainter.Antialiasing)
            for i, v in enumerate(tops):
                bh = max(2.0, v * (h - 2))
                cx = i * bw + bw / 2
                q.fillRect(QRectF(cx - bw * .33, (h - bh) / 2, bw * .66, bh), colour)
            q.end()
            pics.append(pm)
        self._bars = (key, self.data, pics[0], pics[1], bw)
        return pics[0], pics[1], bw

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
            self.pos = self._shown = t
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
        on, off = QColor(theme.ACCENT), QColor(theme.colour(self.back))
        clear = theme.fixed(self.back) or theme.dark()
        if self.data:
            played, ahead, bw = self._bar_pictures(w, h, on, off)
            dpr = self.devicePixelRatioF()        # a bar is played when its middle is: cut between bars, on a whole pixel (in the gap)
            cut = max(0.0, min(float(w), round((math.floor((x - bw / 2) / bw) + 1) * bw * dpr) / dpr))
            if cut > 0:
                p.save()
                p.setClipRect(QRectF(0, 0, cut, h), Qt.IntersectClip)
                p.drawPixmap(0, 0, played)
                p.restore()
            if cut < w:
                p.save()
                p.setClipRect(QRectF(cut, 0, w - cut, h), Qt.IntersectClip)
                p.drawPixmap(0, 0, ahead)
                p.restore()
            p.fillRect(QRectF(x - 1, 0, 2, h), QColor("#ffffff" if clear else theme.TEXT))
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
                p.setBrush(QColor("#f4f4f6" if clear else theme.KNOB))
                if not clear:
                    p.setPen(QPen(QColor(theme.BORDER_HOVER), 1))      # Light: white with an edge, apart from the accent
                p.drawEllipse(QPointF(max(k, min(w - k, x)), h / 2), k, k)
                p.setPen(Qt.NoPen)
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
        on, peak = QColor(theme.ACCENT), QColor(theme.pick("#ffffff", theme.TEXT))
        for i in range(self.n):
            x, bh = i * bw + bw * .14, self.level[i] * (h - 4)
            p.fillRect(QRectF(x, h - bh, bw * .72, bh), on)
            if self.top[i] > .01:
                p.fillRect(QRectF(x, h - self.top[i] * (h - 4) - 2, bw * .72, 2), peak)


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
        shown = (tuple(self.now), tuple(self.top), tuple(self.rms), round(self.corr, 3))
        if got or shown != self._shown:            # paused or quiet, once the bars have fallen: nothing to draw again
            self._shown = shown
            self.update()

    _shown = None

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
            p.fillRect(r, QColor(theme.WELL))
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
        p.fillRect(box, QColor(theme.WELL))
        p.setPen(QColor(255, 255, 255, 26))
        p.drawLine(box.topLeft(), box.bottomRight())
        p.drawLine(box.topRight(), box.bottomLeft())
        if self.dots:
            top = max(.08, max(abs(v) for v in self.dots))
            c0 = box.center()
            p.setClipRect(box)
            p.setPen(QPen(QColor(142, 166, 255, 150), 1.5))
            d, cx, cy, k = self.dots, c0.x(), c0.y(), 32 / top     # all in one call: one call a dot cost more than the drawing
            p.drawPoints(QPolygonF([QPointF(cx + (d[i + 1] - d[i]) * k, cy - (d[i] + d[i + 1]) * k) for i in range(0, len(d) - 1, 2)]))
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
        p.fillRect(r, QColor(theme.WELL))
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
            self.update()

    # a step's height: its name with the detail below it; on one line when the room is short. It asks for the room for all of them,
    # but needs only a few lines: a song with many steps never makes the window taller than the screen.
    ROW, LINE = 46, 22

    def sizeHint(self):
        return QSize(260, 52 if self.across else max(1, len(self.steps)) * self.ROW + 6)

    def minimumSizeHint(self):
        return QSize(120, 52 if self.across else min(max(1, len(self.steps)), 3) * self.LINE + 6)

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
        if not self.across and n * self.ROW + 6 > self.height():
            self._paint_short(p, bold, small)
            return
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
            p.setBrush(QColor(kind_colour(k)))
            p.drawEllipse(QRectF(x, y + 4, 10, 10))
            p.setFont(bold)
            p.setPen(QColor(theme.TEXT))
            p.drawText(QRectF(x + 20, y, tw, 18), Qt.AlignVCenter, elide(a, bold, tw))
            p.setFont(small)
            p.setPen(QColor(theme.TEXT_DIM))
            t = b if k in ("same", "idle") and a != "Output" else f"{b}"
            p.drawText(QRectF(x + 20, y + 18, tw, 18), Qt.AlignVCenter, elide(t, small, tw))

    def _paint_short(self, p: QPainter, bold: QFont, small: QFont):
        """Too little room for two lines a step: one line each, as tall as there's room for; what doesn't fit is counted."""
        steps, n = self.steps, len(self.steps)
        rh = max(float(self.LINE), min(float(self.ROW), (self.height() - 6) / n))
        fit = max(1, int((self.height() - 6) // rh))
        if fit < n:
            steps = steps[:fit - 1] + [("…", f"{n - fit + 1} more: the signal button in the bar shows every step", "idle")]
        tw = self.width() - 24
        for i, (a, b, k) in enumerate(steps):
            y = i * rh + 2.0
            cy = y + rh / 2
            p.setPen(Qt.NoPen)
            if i + 1 < len(steps):
                p.setBrush(QColor(theme.BORDER))
                p.drawRect(QRectF(6, cy + 5, 2, rh - 10))
            p.setBrush(QColor(kind_colour(k)))
            p.drawEllipse(QRectF(2, cy - 5, 10, 10))
            name = elide(a, bold, tw * .55)
            nw = QFontMetricsF(bold).horizontalAdvance(name)
            p.setFont(bold)
            p.setPen(QColor(theme.TEXT))
            p.drawText(QRectF(22, y, nw + 2, rh), Qt.AlignVCenter, name)
            p.setFont(small)
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(QRectF(22 + nw + 8, y, max(0.0, tw - nw - 8), rh), Qt.AlignVCenter, elide(b, small, tw - nw - 8))


class SignalButton(QToolButton):
    """The signal path: a sign in the colour of what happens to the sound, with it in a few words where there's room; a click
    shows all of it. It's there in every look, also while nothing plays."""

    def __init__(self, player: MusicPlayer, over: bool = False):
        super().__init__()
        self.player = player
        self.over = over          # on the Stage's bar or over a picture, which stay dark: Dark's colours in every look
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setIconSize(QSize(16, 16))
        self._words = True
        self._text: str | None = None      # not yet told
        self._kind = None
        self._timer = QTimer(self, interval=700, timeout=self.refresh)
        player.songChanged.connect(self.refresh)
        player.stateChanged.connect(self.refresh)
        player.settingsChanged.connect(lambda _k: self.refresh())
        if player.eq is not None:
            player.eq.changed.connect(self.refresh)
        theme.notifier.changed.connect(self._restyle)
        self.clicked.connect(self._show)
        self.refresh()

    def showEvent(self, e):
        self._timer.start()

    def hideEvent(self, e):
        self._timer.stop()

    def set_words(self, on: bool):
        """The few words beside the sign, or the sign alone (where the room is short)"""
        if on != self._words:
            self._words = on
            self._put_text()

    def _put_text(self):
        self.setText(self._text if self._words and self._text else "")
        self.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if self.text() else Qt.ToolButtonIconOnly)

    def refresh(self):
        text, kind = self.player.signal_word()
        if text != self._text:
            self._text = text
            self._put_text()
            name = "Signal path: " + (text or "nothing plays")
            self.setAccessibleName(name)
            self.setToolTip(name + (". Click for all of it." if text else ""))
        kind = kind or "idle"
        if kind != self._kind:
            self._kind = kind
            self._restyle()

    def _restyle(self):
        kind = self._kind or "idle"
        dark = self.over or theme.dark()
        c = QColor(_KIND[kind][0] if self.over and not theme.HIGH else kind_colour(kind))
        edge = c.darker(210) if dark else c.lighter(150)
        hover = "rgba(255,255,255,20)" if dark else theme.HOVER
        focus = "#ffffff" if self.over else theme.pick("#ffffff", theme.FOCUS)
        self.setStyleSheet(f"QToolButton {{ color: {c.name()}; background: transparent; border: 1px solid {edge.name()}; border-radius: 4px; "
                           f"padding: 4px 7px; font-size: 12px; }} QToolButton:hover {{ background: {hover}; }} "
                           f"QToolButton:focus {{ border-color: {focus}; }}")
        self.setIcon(self._sign(c))

    @staticmethod
    def _sign(c: QColor):
        """The way of the sound, drawn: steps on a line, the last in the colour of what happens to it"""
        from PySide6.QtGui import QIcon
        pm = QPixmap(32, 32)
        pm.setDevicePixelRatio(2)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        soft = QColor(c)
        soft.setAlphaF(.55)
        p.setPen(QPen(soft, 1.4, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(2.5, 8), QPointF(13, 8))
        p.setPen(Qt.NoPen)
        p.setBrush(soft)
        p.drawEllipse(QPointF(3, 8), 1.9, 1.9)
        p.drawEllipse(QPointF(7.8, 8), 1.9, 1.9)
        p.setBrush(c)
        p.drawEllipse(QPointF(12.8, 8), 2.7, 2.7)
        p.end()
        return QIcon(pm)

    def _show(self):
        m = QMenu(self)
        box = QWidget()
        l = QVBoxLayout(box)
        l.setContentsMargins(16, 12, 16, 12)
        t = QLabel("Signal path")
        t.setFont(font(14, QFont.DemiBold))
        l.addWidget(t)
        v = PathView(self.player)
        v.setFixedWidth(330)
        v.refresh()
        l.addWidget(v)
        key = QLabel("  ".join(f'<span style="color:{kind_colour(k)}">●</span> {KIND_WORD[k]}' for k in ("same", "changed", "less")))
        key.setFont(font(11))
        l.addWidget(key)
        a = QWidgetAction(m)
        a.setDefaultWidget(box)
        m.addAction(a)
        box.adjustSize()
        win = self.window()
        if self.mapTo(win, QPoint(0, 0)).y() < win.height() / 2:      # near the top: below the button
            m.popup(self.mapToGlobal(QPoint(0, self.height() + 6)))
        else:
            m.popup(self.mapToGlobal(QPoint(0, -box.sizeHint().height() - 12)))


class LyricsView(QWidget):
    """The lyrics, the line that's sung in the middle, a translation line under each where there's one. A click on a line goes
    there; the right button, what can be done (lyrics by listening, karaoke)."""
    sought = Signal(float)
    menu = Signal(QPoint)

    def __init__(self, player: MusicPlayer, size: float = 25, stage: bool = False):
        super().__init__()
        self.player, self.size, self.stage = player, size, stage
        self.themed = False      # on a panel of the look's own (Studio), not over a picture: its words in the look's colours
        self.setAccessibleName("Lyrics")
        self.setMouseTracking(True)
        self._y = self._to = 0.0
        self._rows: list[tuple[float, float, list[str], list[str]]] = []   # (top, height, the line wrapped, its translation)
        self._width = 0
        self._line = -2
        self._hover = -1
        self._hand = 0.0
        self._anim = QTimer(self, interval=16, timeout=self._step)
        player.lyricsChanged.connect(self._new)
        player.positionChanged.connect(self._on_pos)
        player.lyricsNoted.connect(self.update)
        player.settingsChanged.connect(lambda k: self._new() if k == "lyrics_tr" else None)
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

    def _tr_font(self) -> QFont:
        f = font(self.size * .62, QFont.Normal)
        f.setItalic(True)
        return f

    def _layout(self):
        if self._width == self.width() and len(self._rows) == len(self.player.lyrics.lines):
            return
        self._width = self.width()
        self._rows, y = [], 0.0
        f = self._font(True)
        lh = QFontMetricsF(f).height() * 1.04
        tf = self._tr_font()
        th = QFontMetricsF(tf).height() * 1.04
        show_tr = self.player.lyrics_tr and self.player.lyrics.translated
        for x in self.player.lyrics.lines:
            parts = self._wrap(x.text, f, max(60, self.width() - 12))
            tr = self._wrap(x.tr, tf, max(60, self.width() - 12)) if show_tr and x.tr else []
            h = (lh * len(parts) if x.text else lh * .6) + th * len(tr)
            self._rows.append((y, h, parts, tr))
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
                y, h, _, _ = self._rows[i]
                self._to = y + h / 2
            elif i < 0 and time.monotonic() - self._hand > 4:
                self._to = self._rows[0][1] / 2 if self._rows else 0.0
            if access.calm():
                self._y = self._to
            elif self.isVisible():
                self._anim.start()
            self.update()
        elif self.isVisible() and 0 <= i < len(self.player.lyrics.lines) and self.player.lyrics.lines[i].words:
            self._update_line(i)

    def _update_line(self, i: int):
        """Word by word, only the line that's sung changes: only it is painted again (it was all of them, thirty times a second)"""
        self._layout()
        if self._anim.isActive() or self._hover >= 0 or not 0 <= i < len(self._rows):
            self.update()
            return
        y, rh, _, _ = self._rows[i]
        top = self._top() + y
        self.update(0, int(top) - 3, self.width(), int(rh) + 8)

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
        return next((i for i, (a, h, _, _) in enumerate(self._rows) if a + top <= y <= a + top + h), -1)

    def mouseMoveEvent(self, e):
        i = self._hit(e.position().y()) if self.player.lyrics.timed else -1
        if i != self._hover:
            self._hover = i
            self.setCursor(Qt.PointingHandCursor if i >= 0 else Qt.ArrowCursor)
            self.update()

    def leaveEvent(self, e):
        self._hover = -1
        self.update()

    def contextMenuEvent(self, e):
        self.menu.emit(e.globalPos())

    def mouseReleaseEvent(self, e):
        i = self._hit(e.position().y()) if self.player.lyrics.timed and e.button() == Qt.LeftButton else -1
        if i >= 0:
            self._hand = 0.0
            self.sought.emit(self.player.lyrics.lines[i].at)
        else:
            e.ignore()

    def _ink(self, a: int) -> QColor:
        c = QColor(theme.TEXT) if self.themed and not theme.dark() else QColor(255, 255, 255)
        c.setAlpha(max(0, min(255, a)))
        return c

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.TextAntialiasing)
        ly = self.player.lyrics
        note = self.player.lyrics_note
        if not ly:
            if not self.stage:
                p.setFont(font(15))
                p.setPen(self._ink(150))
                p.drawText(self.rect(), Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWordWrap, (note or "No lyrics here.\n\nPut an .lrc or .txt "
                           "file with the song's name beside it, or have them in its tags; or right-click here to have them written "
                           "by listening, on this PC.") if self.player.now() else "")
            elif note:
                p.setFont(font(15))
                p.setPen(QColor(255, 255, 255, 190))
                p.drawText(self.rect().adjusted(0, 0, 0, -18), Qt.AlignHCenter | Qt.AlignBottom | Qt.TextWordWrap, note)
            return
        self._layout()
        top, h = self._top(), self.height()
        align = Qt.AlignHCenter if self.stage else Qt.AlignLeft
        for i, (y, rh, parts, _tr) in enumerate(self._rows):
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
            c = self._ink(int(a * max(0.0, fade)))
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
                    p.setPen(self._ink(int(c.alpha() * .5)))
                    p.drawText(r, int(align | Qt.AlignVCenter), part)
                    frac = max(0.0, min(1.0, (sung * total - passed) / max(1, len(part))))
                    tw = QFontMetricsF(f).horizontalAdvance(part)
                    x0 = (self.width() - tw) / 2 if self.stage else 0
                    if frac > 0:
                        p.save()
                        p.setClipRect(QRectF(x0 - 4, r.top(), tw * frac + 4, lh))
                        hot = QColor(theme.ACCENT_TEXT) if self.themed and not theme.dark() else QColor(255, 178, 138)
                        hot.setAlpha(c.alpha())
                        p.setPen(hot if frac < 1 else c)
                        p.drawText(r, int(align | Qt.AlignVCenter), part)
                        p.restore()
                passed += len(part) + 1
            if self._rows[i][3]:
                tf = self._tr_font()
                th = QFontMetricsF(tf).height() * 1.04
                p.setFont(tf)
                p.setPen(self._ink(int(c.alpha() * .62)))
                ty = y + (lh * len(parts) if ly.lines[i].text else lh * .6)
                for k, part in enumerate(self._rows[i][3]):
                    p.drawText(QRectF(0, ty + k * th, self.width(), th), int(align | Qt.AlignVCenter), part)
        # what it is: a draft by listening, or listening now
        mark = note or ({"written": "A draft: written by listening, on this PC", "timed": "Timed by listening, on this PC: a draft",
                         "tapped": "Timed by you"}
                        .get(ly.draft, ""))
        if mark:
            p.setFont(font(11 if not self.stage else 12))
            fm = QFontMetricsF(p.font())
            r = QRectF(0, h - fm.height() - 2, self.width(), fm.height() + 2)
            if self.stage:
                p.setPen(QColor(0, 0, 0, 150))
                p.drawText(r.translated(0, 1), int(Qt.AlignHCenter | Qt.AlignVCenter), mark)
            p.setPen(self._ink(150))
            p.drawText(r, int((Qt.AlignHCenter if self.stage else Qt.AlignRight) | Qt.AlignVCenter), mark)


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
    m = QMenu(parent)
    fill_song_menu(m, page, rows, extra)
    m.popup(at)
    return m


def fill_song_menu(m: QMenu, page, rows, extra=None):
    """The song menu's actions, into m (context_menu shows it)"""
    pl = page.player
    m.setToolTipsVisible(True)
    m.addAction("Play", lambda: page.play(rows, 0))
    m.addAction("Play next", lambda: pl.add(rows, True))
    m.addAction("Add to the queue", lambda: pl.add(rows))
    radio = m.addMenu("Song radio")
    one = len(rows) == 1
    radio.addAction("Songs like this" if one else "Songs like these", lambda: page.start_radio(rows))
    radio.addAction("Like this, but calmer" if one else "Like these, but calmer", lambda: page.start_radio(rows, "calmer"))
    radio.addAction("Like this, but livelier" if one else "Like these, but livelier", lambda: page.start_radio(rows, "livelier"))
    if len(rows) >= 2:
        radio.addAction("A path from the first to the last", lambda: page.start_path(rows[0], rows[-1]))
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
    held = all(page.lib.is_held(r) for r in rows)
    a = m.addAction("Never play by itself")
    a.setCheckable(True)
    a.setChecked(held)
    a.setToolTip("Kept out of albums and lists that play on, shuffles, song radio, AutoMix's next song and Surprise me: it plays "
                 "when you choose it yourself, with a double-click or Play")
    a.triggered.connect(lambda on: page.hold(rows, on))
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
    if len(rows) <= 4:
        m.addAction("Compare these" if len(rows) > 1 else "Compare with other versions", lambda: page.show_compare([x.path for x in rows]))
    m.addAction("Export as you hear it…", lambda: page.show_deliver(list(dict.fromkeys(x.path for x in rows))))
    m.addAction("Convert…", lambda: page.show_convert(rows))
    m.addAction("Copy to a phone or USB…", lambda: page.show_carry(rows))
    cue = list(dict.fromkeys(x.path for x in rows if x.sub))
    if cue:
        a = m.addAction("Split into files…", lambda: page.show_convert(
            [s for p in cue for s in page.lib.songs("s.path=? COLLATE NOCASE", (p,), "s.sub")] or [x for x in rows if x.sub], split=True))
        a.setToolTip("Each song of the CUE sheet into a file of its own, cut at its sample")
    m.addAction("Lyrics by listening…", lambda: page.listen_lyrics(rows))
    if len(rows) == 1:
        m.addAction("Time the lyrics by tapping…", lambda: page.show_tap(r))
    folders = list(dict.fromkeys(os.path.dirname(x.path) for x in rows if x.path))
    if (r.id or 0) >= 0 and folders:
        a = m.addAction("This is an audiobook", lambda: page.mark_books(folders, True))
        a.setToolTip("Its folder goes to Audiobooks: it goes on where it was left, and isn't among the songs")
    m.addAction("Check for faults…", lambda: page.show_deliver(list(dict.fromkeys(x.path for x in rows)), True))
    files = list(dict.fromkeys(x.path for x in rows if not x.sub))
    a = m.addAction("Edit tags…", lambda: page.show_tags(files))
    if not files:
        a.setEnabled(False)
        a.setToolTip("Songs from a cue sheet: their names are in the .cue file")
    m.addAction("Properties…", lambda: page.properties(r))
    if extra:
        m.addSeparator()
        extra(m)


class ScanBar(QWidget):
    """What a scan is doing, and a button to stop it. Only for one that takes a while: most are over at once."""

    def __init__(self, page, stage: bool = False):
        super().__init__()
        self.page = page
        self.text = Elided("", 13, QFont.Normal, "#d4d7e6" if stage else "TEXT_DIM")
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


class MoreButton(QToolButton):
    """Studio's way into its now playing, which shows far more than lyrics: the song's waveform, spectrum, equalizer, lyrics,
    signal path, levels and what's next. A word, not an icon: "…" opens a menu everywhere else. The chevron says which way it
    goes, up into the view and down back out of it; while the view is open it's lit as a chosen item is. Its name stays the
    same for a screen reader, which says whether it's pressed."""
    OPEN_TIP = "More about this song: its waveform, spectrum, lyrics, levels and what's next (T)"
    BACK_TIP = "Back to your music (T)"

    def __init__(self):
        super().__init__()
        self.setText("More")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAttribute(Qt.WA_Hover)
        self.setAccessibleName("More about this song")
        self.setFixedHeight(30)
        self.toggled.connect(self._said)
        self._said(False)

    def set_open(self, on: bool):
        """Whether the view it opens is the one shown (clicked isn't sent)"""
        if self.isChecked() != bool(on):
            self.setChecked(bool(on))

    def _said(self, on: bool):
        self.setToolTip(self.BACK_TIP if on else self.OPEN_TIP)
        self.setAccessibleDescription(self.BACK_TIP.split(" (")[0] if on else "Opens the waveform, spectrum, lyrics, levels and what's next")
        self.update()

    def _fonts(self):
        return font(12.5, QFont.Medium), theme.icon_font(9) if theme.icon_families() else font(10)

    def sizeHint(self):
        f, _ = self._fonts()
        return QSize(round(10 + QFontMetricsF(f).horizontalAdvance(self.text()) + 6 + 12 + 10), 30)

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        r = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        on, hot, down = self.isChecked(), self.underMouse(), self.isDown()
        lit = QColor(255, 255, 255, 14 if down else 20) if theme.dark() else QColor(theme.HOVER)
        fill = QColor(theme.SELECT) if on else lit if (hot or down) else QColor(0, 0, 0, 0)
        if on and (hot or down):
            fill = fill.lighter(118) if theme.dark() else fill.darker(104)
        edge = QColor(theme.ACCENT) if on else QColor(theme.BORDER).lighter(140 if hot else 115) if theme.dark() \
            else QColor(theme.BORDER).darker(125 if hot else 108)
        if on:
            edge.setAlpha(150)
        p.setPen(QPen(edge, 1))
        p.setBrush(fill)
        p.drawRoundedRect(r, 4, 4)
        if self.hasFocus():                     # the bar's buttons show the keyboard's place in white
            p.setPen(QPen(QColor(theme.pick("#ffffff", theme.FOCUS)), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 3, 3)
        f, gf = self._fonts()
        ink = QColor(theme.SELECT_TEXT) if on else QColor(theme.TEXT)
        if not self.isEnabled():
            ink = QColor(theme.TEXT_DIM)
        p.setFont(f)
        p.setPen(ink)
        tw = QFontMetricsF(f).horizontalAdvance(self.text())
        p.drawText(QRectF(10, 0, tw + 1, r.height() + 1), Qt.AlignLeft | Qt.AlignVCenter, self.text())
        p.setFont(gf)
        p.setPen(ink if on or hot else QColor(theme.TEXT_DIM))
        g = theme.ICONS["down" if on else "up"] if theme.icon_families() else ("▾" if on else "▴")
        p.drawText(QRectF(10 + tw + 6, 0, 12, r.height() + 1), Qt.AlignCenter, g)


class MusicBar(QFrame):
    """The bar at the bottom. The same controls in the same order in every look."""

    def __init__(self, page, style: str):
        super().__init__()
        self.page, pl = page, page.player
        self.player, self.style_ = pl, style
        self.setObjectName("musicBar")
        stage = style == "stage"
        theme.styled(self, lambda: f"QFrame#musicBar {{ background: {'rgba(6,7,16,214)' if stage else theme.PANEL}; "
                                   f"border-top: 1px solid {'rgba(255,255,255,24)' if stage else theme.BORDER}; }}")
        if stage:
            theme.keep_dark(self)      # over the Stage's scene: Dark's buttons and words in every look
            theme.styled(self, lambda: (theme.dark_sheet() if theme.LIGHT and not theme.HIGH else "")
                                       + "QFrame#musicBar { background: rgba(6,7,16,214); border-top: 1px solid rgba(255,255,255,24); }")
        c = "#f2f3f8" if stage else "TEXT"
        dim = "#c3c7da" if stage else "TEXT_DIM"
        self.cover = CoverView(page.covers, 56 if style != "studio" else 42)
        self.cover.setCursor(Qt.PointingHandCursor)
        self.cover.setToolTip("Now playing")
        self.cover.clicked.connect(page.toggle_now)
        # the song's name goes to it in the look that's open, the artist's to the artist; a right-click: the song's menu
        self.title, self.artist = Link("", 14, QFont.DemiBold, c), Link("", 12.5, QFont.Normal, dim)
        self.title.setAccessibleName("Song playing")
        self.artist.setAccessibleName("Its artist")
        self.title.clicked.connect(lambda: page.show_song())
        self.artist.clicked.connect(self._to_artist)
        for x in (self.title, self.artist):
            x.menuWanted.connect(self._song_menu)
        self.fav = button("heart", "Favourite", 38, 16, c)
        self.fav.setCheckable(True)
        self.fav.clicked.connect(self._on_fav)
        self.shuffle = button("shuffle", "Shuffle (Ctrl+Shift+H). Right-click for more ways to shuffle", 38, 15, dim)
        self.shuffle.setCheckable(True)
        self.shuffle.clicked.connect(lambda on: pl.set_shuffle(on))
        self.shuffle.setContextMenuPolicy(Qt.CustomContextMenu)
        self.shuffle.customContextMenuRequested.connect(lambda at: page.shuffle_menu(self.shuffle.mapToGlobal(at)))
        self.prev = button("prev", "Previous song (Shift+P)", 38, 16, c)
        self.prev.clicked.connect(pl.previous)
        self.playb = button("play", "Play (Space)", 44, 18, round_=True, over=stage)
        self.playb.clicked.connect(pl.toggle)
        self.nextb = button("next", "Next song (Shift+N)", 38, 16, c)
        self.nextb.clicked.connect(pl.next)
        self.rep = button("repeat", "Repeat", 38, 15, dim)
        self.rep.setCheckable(True)
        self.rep.clicked.connect(self._on_repeat)
        self.seek = Seek(wave=style == "studio", height=40 if style == "studio" else 18,
                         back="#3a3a41" if stage else ("#55555e", "#c4c4cc") if style == "studio" else ("#3a3a41", theme._LIGHT["TRACK"]))
        self.seek.sought.connect(pl.seek)
        f = font(12, mono=True)
        self.t0, self.t1 = QLabel("0:00"), QLabel("0:00")
        for t in (self.t0, self.t1):
            t.setFont(f)
            theme.styled(t, lambda: f"color: {theme.colour(dim)}; background: transparent;")
            t.setMinimumWidth(QFontMetricsF(f).horizontalAdvance("00:00.0" if style == "studio" else "0:00") + 4)
        self.t0.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.signal = SignalButton(pl, over=stage)
        if style == "studio":       # Studio's now playing shows far more than lyrics: More, in and out of it
            self.lyr = MoreButton()
            self.lyr.clicked.connect(lambda: (page.toggle_now(), self.lyr.set_open(page.in_now)))
        else:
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
        self.signal.set_words(w >= 1160)      # always there: the sign alone where the room is short
        for wid, need in ((self.slider, 1020), (self.lyr, 800), (self.eq, 740), (self.fx, 600), (self.vol, 640), (self.fav, 820), (self.shuffle, 720), (self.rep, 720)):
            show = w >= need
            if wid.isVisibleTo(self) != show:
                wid.setVisible(show)
        self.leftw.setMinimumWidth(150 if w > 700 else 110)

    def _to_artist(self):
        r = self.player.now()
        if r is not None and r.artist:
            self.page.go("artist", r.artist)

    def _song_menu(self, at: QPoint):
        r = self.player.now()
        if r is not None:
            context_menu(self.page, [self.page.lib.by_path(r.path, r.sub or 0) or r], self, at)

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
        look = {"library": "Library", "studio": "Studio", "stage": "Stage"}.get(self.style_, "")
        self.title.set_link(r is not None, f"Show it in {look}. Right-click for the song's menu")
        self.artist.set_link(r is not None and bool(r.artist), "Go to the artist. Right-click for the song's menu")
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
        if isinstance(self.lyr, MoreButton):   # lit in Studio's now playing, not in Studio itself
            self.lyr.set_open(self.page.in_now)
