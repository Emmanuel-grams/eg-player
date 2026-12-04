"""Lyrelight's own visuals, drawn with Qt from the sound engine's spectrum and tap: Bars, Wave, Rings (around the cover) and
Stereo. Light on the processor, and calm with less motion: slower, no trails. MilkDrop (milkdrop.py) is beside them."""
from __future__ import annotations

import math
import time
from collections import deque

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget

from .. import access, theme
from .covers import drawn

MODES = (("bars", "Bars"), ("wave", "Wave"), ("rings", "Rings"), ("stereo", "Stereo"))
BANDS = 64


def lighter(c: QColor, by: float) -> QColor:
    """Towards white by `by` (0..1)"""
    return QColor.fromRgbF(c.redF() + (1 - c.redF()) * by, c.greenF() + (1 - c.greenF()) * by, c.blueF() + (1 - c.blueF()) * by)


class Painted(QWidget):
    """One of MODES, filling itself; `page` gives the covers and the player"""

    def __init__(self, page, mode: str = "bars", parent=None):
        super().__init__(parent)
        self.page, self.player = page, page.player
        self.mode = mode if mode in dict(MODES) else "bars"
        self.level = [0.0] * BANDS
        self.top = [0.0] * BANDS
        self.bass = 0.0
        self.waves: deque[list[float]] = deque(maxlen=6)
        self.dots: list[float] = []
        self._trail: QImage | None = None
        self._colour = QColor(theme.ACCENT)
        self._cover = None
        self._cover_key = None
        self._at = time.perf_counter()
        self._quiet = 0
        self._timer = QTimer(self, interval=16, timeout=self._step)
        self._timer.setTimerType(Qt.PreciseTimer)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.setAccessibleName(f"Visuals: {dict(MODES)[self.mode]}")
        self.player.songChanged.connect(self._song)
        page.covers.ready.connect(self._cover_ready)
        self._song()

    def set_mode(self, mode: str):
        if mode in dict(MODES) and mode != self.mode:
            self.mode = mode
            self.waves.clear()
            self._trail = None
            self.setAccessibleName(f"Visuals: {dict(MODES)[mode]}")
            self.update()

    def _song(self):
        r = self.player.now()
        c = QColor(r.color) if r is not None and r.color else QColor()
        self._colour = c if c.isValid() and c.saturationF() > .18 and c.valueF() > .25 else QColor(theme.ACCENT)
        self._cover_key = (r.cover, r.album or r.title, r.artist) if r is not None else None
        self._cover = None
        self._cover_ready(r.cover if r is not None else "")

    def _cover_ready(self, name: str):
        k = self._cover_key
        if k is None or name != k[0]:
            if k is not None and not k[0] and self._cover is None:
                self._cover = drawn(k[1] or "", k[2] or "", 360)
            return
        pm = self.page.covers.get(k[0], 360) if k[0] else None
        self._cover = pm if pm is not None and not pm.isNull() else drawn(k[1] or "", k[2] or "", 360)
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        self._at = time.perf_counter()
        self._timer.start(33 if access.calm() else 16)

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    # ---- the music, each picture
    def _step(self):
        if self.window().isMinimized():
            return
        now = time.perf_counter()
        n = min(6.0, max(.25, (now - self._at) * 60))      # in 60ths of a second
        self._at = now
        e = self.player.engine
        on = e is not None and self.player.playing and not self.player.paused
        calm = access.calm()
        moving = False
        if self.mode in ("bars", "rings"):
            got = e.spectrum(BANDS, 30.0, 16000.0) if on else None
            fall, drop = (.02 if calm else .045) * n, .008 * n
            for i in range(BANDS):
                v = max(0.0, min(1.0, (got[i] + 66 + i * 14 / BANDS) / 66)) if got else 0.0
                if calm:
                    v = self.level[i] + (v - self.level[i]) * .25
                self.level[i] = max(v, self.level[i] - fall)
                self.top[i] = max(self.level[i], self.top[i] - drop)
                moving = moving or self.top[i] > .001
            low = max(self.level[:4])
            self.bass += (low - self.bass) * (1 - (.6 if low > self.bass else .9) ** n)
        else:
            got = e.scope(1024) if on else None
            if self.mode == "wave":
                mono = [(got[i] + got[i + 1]) * .5 for i in range(0, len(got), 2)] if got else [0.0] * 1024
                self.waves.append(mono)
                if calm:
                    while len(self.waves) > 1:
                        self.waves.popleft()
                moving = bool(got) or any(abs(v) > 1e-4 for w in self.waves for v in w[::16])
            else:
                self.dots = got or []
                moving = bool(got) or self._trail is not None
        if moving or self._quiet < 30:
            self._quiet = 0 if moving else self._quiet + 1
            self.update()

    # ---- the pictures
    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#000000"))
        p.setRenderHint(QPainter.Antialiasing)
        getattr(self, "_" + self.mode)(p, float(self.width()), float(self.height()))

    def _bars(self, p: QPainter, w: float, h: float):
        base = h * .66
        bw = w / BANDS
        c = self._colour
        g = QLinearGradient(0, base - h * .6, 0, base)
        g.setColorAt(0, lighter(c, .45))
        g.setColorAt(1, c)
        mirror = QColor(c)
        mirror.setAlphaF(.22)
        for i in range(BANDS):
            x, bh = i * bw + bw * .16, self.level[i] * h * .6
            p.fillRect(QRectF(x, base - bh, bw * .68, bh), QBrush(g))
            p.fillRect(QRectF(x, base + 3, bw * .68, bh * .35), mirror)
            if self.top[i] > .01:
                p.fillRect(QRectF(x, base - self.top[i] * h * .6 - 3, bw * .68, 2), QColor(255, 255, 255, 220))
        p.fillRect(QRectF(0, base + 1, w, 1), QColor(255, 255, 255, 30))

    def _wave(self, p: QPainter, w: float, h: float):
        mid = h / 2
        for k, wave in enumerate(self.waves):
            newest = k == len(self.waves) - 1
            path = QPainterPath()
            step = max(1, len(wave) // max(1, int(w / 2)))
            pts = wave[::step]
            for j, v in enumerate(pts):
                pt = QPointF(j * w / max(1, len(pts) - 1), mid - max(-1.0, min(1.0, v * 1.6)) * h * .38)
                path.moveTo(pt) if j == 0 else path.lineTo(pt)
            c = QColor(self._colour)
            if newest:
                glow = QColor(c)
                glow.setAlphaF(.25)
                p.setPen(QPen(glow, 8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawPath(path)
                p.setPen(QPen(lighter(c, .35), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            else:
                c.setAlphaF(.07 + .10 * k / max(1, len(self.waves)))
                p.setPen(QPen(c, 2))
            p.drawPath(path)

    def _rings(self, p: QPainter, w: float, h: float):
        cx, cy = w / 2, h / 2
        r = min(w, h) * .2 * (1 + .07 * self.bass)
        c = self._colour
        halo = QRadialGradient(QPointF(cx, cy), r * 2.6)
        hc = QColor(c)
        hc.setAlphaF(.10 + .22 * self.bass)
        halo.setColorAt(0, hc)
        halo.setColorAt(1, QColor(0, 0, 0, 0))
        p.fillRect(QRectF(0, 0, w, h), QBrush(halo))
        count = BANDS * 2
        reach = min(w, h) * .26
        for i in range(count):
            j = i if i < BANDS else count - 1 - i          # the same both ways round, so it's whole
            a = -math.pi / 2 + i * 2 * math.pi / count
            length = 4 + self.level[j] * reach
            ca, sa = math.cos(a), math.sin(a)
            col = lighter(c, .5 * self.level[j])
            p.setPen(QPen(col, max(2.0, r * 2 * math.pi / count * .55), Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(cx + ca * (r + 6), cy + sa * (r + 6)), QPointF(cx + ca * (r + 6 + length), cy + sa * (r + 6 + length)))
        if self._cover is not None:
            clip = QPainterPath()
            clip.addEllipse(QPointF(cx, cy), r, r)
            p.save()
            p.setClipPath(clip)
            p.drawPixmap(QRectF(cx - r, cy - r, 2 * r, 2 * r), self._cover, QRectF(self._cover.rect()))
            p.restore()
        p.setPen(QPen(QColor(255, 255, 255, 60), 1.5))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(cx, cy), r, r)

    def _stereo(self, p: QPainter, w: float, h: float):
        """Left and right against each other: up when they're the same, sideways when they differ. What was drawn fades."""
        size = int(min(w, h) * .9)
        if size < 16:
            return
        if self._trail is None or self._trail.width() != size:
            self._trail = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
            self._trail.fill(Qt.transparent)
        t = QPainter(self._trail)
        t.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        t.fillRect(self._trail.rect(), QColor(0, 0, 0, 120 if access.calm() else 200))
        t.setCompositionMode(QPainter.CompositionMode_SourceOver)
        t.setRenderHint(QPainter.Antialiasing)
        c = lighter(self._colour, .3)
        c.setAlphaF(.55)
        t.setPen(QPen(c, 1.6))
        half = size / 2
        d = self.dots
        k = half * .7
        pts = [QPointF(half + (d[i] - d[i + 1]) * k * .7071, half - (d[i] + d[i + 1]) * k * .7071) for i in range(0, len(d) - 1, 2)]
        if pts:
            t.drawPolyline(pts)
        t.end()
        x, y = (w - size) / 2, (h - size) / 2
        p.setPen(QPen(QColor(255, 255, 255, 22), 1))
        p.drawLine(QPointF(x + half, y), QPointF(x + half, y + size))
        p.drawLine(QPointF(x, y + half), QPointF(x + size, y + half))
        p.drawImage(QPointF(x, y), self._trail)
        if not d and self._quiet > 25:
            self._trail = None
