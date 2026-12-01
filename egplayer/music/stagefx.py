"""What flies over the stage's map: rings, sparks, lines between albums, and the cover on its way into the card."""
from __future__ import annotations

import math
import random
import time

from PySide6.QtCore import QEasingCurve, QPointF, QPropertyAnimation, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QWidget

from .. import access


def out(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


class FxLayer(QWidget):
    """Lies over everything and takes no clicks. Only there while something moves."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.NoFocus)
        self.items: list[dict] = []
        self._was = QRectF()
        self._rnd = random.Random(3)
        self._timer = QTimer(self, interval=16, timeout=self._step)
        self._timer.setTimerType(Qt.PreciseTimer)
        self.hide()

    def _add(self, kind: str, lasts: float, after: float = 0.0, **k):
        if access.calm():
            return
        k.update(kind=kind, lasts=lasts, t0=time.perf_counter() + after)
        self.items = self.items[-40:] + [k]
        if self.isHidden():
            self.setGeometry(self.parentWidget().rect())
            self.show()
            self.raise_()
        self._timer.start()

    def clear(self):
        done = [i.get("done") for i in self.items]
        self.items = []
        for d in done:
            if d:
                d()
        self._timer.stop()
        self.hide()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    # ---- what there is
    def ring(self, at: QPointF, color: QColor, size: float = 260, lasts: float = .9, after: float = 0.0, width: float = 5.0, square: bool = False):
        self._add("ring", lasts, after, at=at, color=QColor(color), size=size, width=width, square=square)

    def flash(self, at: QPointF, color: QColor, size: float = 200, lasts: float = .5):
        self._add("flash", lasts, 0.0, at=at, color=QColor(color), size=size)

    def sparks(self, at: QPointF, color: QColor, n: int = 46, speed: float = 420, lasts: float = 1.15):
        r = self._rnd
        bits = []
        for _ in range(n):
            a, v = r.uniform(0, math.tau), speed * r.uniform(.25, 1.0)
            c = QColor(color).lighter(r.randint(90, 170)) if r.random() < .7 else QColor(255, 154, 104)
            bits.append((math.cos(a) * v, math.sin(a) * v - 60, r.uniform(2.5, 8.5), r.uniform(0, 360), r.uniform(-420, 420), c, r.uniform(.6, 1.0)))
        self._add("sparks", lasts, 0.0, at=at, bits=bits)

    def lines(self, points, color: QColor, lasts: float = 2.6):
        """points: a function that says where they go, from the first to all others; asked for every picture"""
        self._add("lines", lasts, .12, points=points, color=QColor(color))

    def sweep(self, color: QColor, lasts: float = .8, after: float = 0.0):
        """A band of light across the whole picture."""
        self._add("sweep", lasts, after, color=QColor(color))

    def fly(self, pm: QPixmap, a: QRectF, b: QRectF, done=None, lasts: float = .62, turn: bool = True):
        if access.calm():
            if done:
                done()
            return
        self._add("fly", lasts, 0.0, pm=pm, a=QRectF(a), b=QRectF(b), done=done, turn=turn)

    def _step(self):
        now = time.perf_counter()
        over = [i for i in self.items if now - i["t0"] >= i["lasts"]]
        self.items = [i for i in self.items if now - i["t0"] < i["lasts"]]
        for i in over:
            if i.get("done"):
                i["done"]()
        if not self.items:
            self._timer.stop()
            self.hide()
            return
        r = QRectF()
        for i in self.items:
            if i["kind"] not in ("ring", "flash"):
                r = QRectF(self.rect())
                break
            s = i["size"] + i.get("width", 0) * 4 + 8
            if i.get("square"):
                s *= 1.02
            r = r.united(QRectF(i["at"].x() - s, i["at"].y() - s, 2 * s, 2 * s))
        self.update(r.united(self._was).toAlignedRect())  # no more than has to be
        self._was = r

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        now = time.perf_counter()
        for i in self.items:
            t = now - i["t0"]
            if t < 0:
                continue
            x = min(1.0, t / i["lasts"])
            p.save()
            getattr(self, "_" + i["kind"])(p, i, t, x)
            p.restore()

    # ---- drawing
    def _ring(self, p, i, t, x):
        r = i["size"] * out(x)
        c = QColor(i["color"])
        c.setAlphaF(max(0.0, (1 - x) ** 1.4) * .9)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(c, max(.6, i["width"] * (1 - x))))
        if i["square"]:
            p.drawRoundedRect(QRectF(i["at"].x() - r, i["at"].y() - r, 2 * r, 2 * r), 10 + r * .1, 10 + r * .1)
        else:
            p.drawEllipse(i["at"], r, r)
        c.setAlphaF(c.alphaF() * .25)
        p.setPen(QPen(c, i["width"] * 3.2 * (1 - x) + 1))
        p.drawEllipse(i["at"], r * .97, r * .97)

    def _flash(self, p, i, t, x):
        g = QRadialGradient(i["at"], i["size"] * (.6 + .4 * out(x)))
        c = QColor(i["color"]).lighter(140)
        c.setAlphaF((1 - x) ** 2 * .75)
        g.setColorAt(0, c)
        c = QColor(c)
        c.setAlpha(0)
        g.setColorAt(1, c)
        p.setCompositionMode(QPainter.CompositionMode_Plus)
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawEllipse(i["at"], i["size"], i["size"])

    def _sparks(self, p, i, t, x):
        p.setPen(Qt.NoPen)
        drag = (1 - math.exp(-3.2 * t)) / 3.2
        for vx, vy, s, a, spin, c, life in i["bits"]:
            k = x / life
            if k >= 1:
                continue
            q = i["at"] + QPointF(vx * drag, vy * drag + 190 * t * t)
            c = QColor(c)
            c.setAlphaF((1 - k) ** 1.2)
            p.save()
            p.translate(q)
            p.rotate(a + spin * t)
            s *= 1 - .6 * k
            p.setBrush(c)
            p.drawRoundedRect(QRectF(-s / 2, -s / 2, s, s), s * .2, s * .2)
            p.restore()

    def _lines(self, p, i, t, x):
        pts = i["points"]()
        if len(pts) < 2:
            return
        a = pts[0]
        fade = min(1.0, (1 - x) / .35)
        for n, b in enumerate(pts[1:]):
            k = out((t - n * .045) / .55)
            if k <= 0:
                continue
            d = b - a
            q = a + d * k
            g = QLinearGradient(a, b)
            c = QColor(i["color"])
            c.setAlphaF(.75 * fade)
            g.setColorAt(0, c)
            c = QColor(c)
            c.setAlphaF(.28 * fade)
            g.setColorAt(1, c)
            path = QPainterPath(a)
            bend = QPointF(-d.y(), d.x()) * (.12 if n % 2 else -.12)
            path.quadTo(a + d * .5 * k + bend * k, q)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(g, 1.8))
            p.drawPath(path)
            if k < 1:
                c = QColor(255, 255, 255)
                c.setAlphaF(.9 * fade)
                p.setPen(Qt.NoPen)
                p.setBrush(c)
                p.drawEllipse(q, 3, 3)

    def _sweep(self, p, i, t, x):
        w = self.width()
        at = -.35 * w + 1.7 * w * x
        g = QLinearGradient(at - w * .22, 0, at + w * .22, self.height() * .25)
        c = QColor(i["color"])
        for k, al in ((0, 0.0), (.5, .22 * math.sin(math.pi * x)), (1, 0.0)):
            c = QColor(c)
            c.setAlphaF(max(0.0, al))
            g.setColorAt(k, c)
        p.setCompositionMode(QPainter.CompositionMode_Plus)
        p.fillRect(self.rect(), g)

    def _fly(self, p, i, t, x):
        k = x * x * (3 - 2 * x)
        a, b = i["a"], i["b"]
        ca, cb = a.center(), b.center()
        up = QPointF((ca.x() + cb.x()) / 2, min(ca.y(), cb.y()) - 90) if i["turn"] else (ca + cb) / 2
        c = ca * (1 - k) ** 2 + up * (2 * k * (1 - k)) + cb * k ** 2
        s = a.width() + (b.width() - a.width()) * k
        s *= 1 + (.35 if i["turn"] else .15) * math.sin(math.pi * k)
        p.translate(c)
        if not i["turn"]:  # a folder, straight to its place
            p.setOpacity(1.0 if x < .85 else (1 - x) / .15)
            p.drawPixmap(QRectF(-s / 2, -s / 2, s, s), i["pm"], QRectF(i["pm"].rect()))
            return
        p.rotate(-9 * math.sin(math.pi * k))
        turn = math.cos(math.tau * k)     # once around, like a card
        p.scale(max(.04, abs(turn)), 1.0)
        q = QRectF(-s / 2, -s / 2, s, s)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 110))
        p.drawRoundedRect(q.translated(0, s * .07), 7, 7)
        path = QPainterPath()
        path.addRoundedRect(q, 6, 6)
        p.setClipPath(path)
        p.drawPixmap(q, i["pm"], QRectF(i["pm"].rect()))
        if turn < 0:  # its back is a little darker
            p.fillRect(q, QColor(6, 7, 16, 120))


def slide(w: QWidget, frm, to, ms: int = 420) -> QPropertyAnimation | None:
    """Moves something to where it belongs."""
    if access.calm():
        w.move(to)
        return None
    a = QPropertyAnimation(w, b"pos", w)
    a.setStartValue(frm)
    a.setEndValue(to)
    a.setDuration(ms)
    a.setEasingCurve(QEasingCurve.OutCubic)
    a.start(QPropertyAnimation.DeleteWhenStopped)
    return a
