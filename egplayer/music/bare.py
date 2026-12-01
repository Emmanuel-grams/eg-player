"""The Stage as its own screen saver: what's in front of the scene fades, the scene and the music in it go on.

The scene is taken out of its place and laid over the whole window. What's seen stays where it was on the screen and grows from there, so
nothing cuts; on the way back it's the same the other way round.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QObject, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap, QRegion
from PySide6.QtWidgets import QApplication, QWidget

from .. import access

FADE, OPENS, BACK = 1.0, 2.8, .55     # seconds: the controls go, the scene grows; both come back
ANGLE = 22.0                          # ... and a camera angle stays


def _ease(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


class Veil(QWidget):
    """A picture of the controls, which comes or goes."""

    def __init__(self, window: QWidget):
        super().__init__(window)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.picture = QPixmap()
        self.origin = QPoint()          # where on the screen it belongs
        self.alpha = 1.0
        self._a = self._b = 1.0
        self._t0, self._takes = 0.0, 0.0
        self._timer = QTimer(self, interval=16, timeout=self._step)

    def put(self, picture: QPixmap, origin: QPoint):
        self.picture, self.origin = picture, origin
        self.update()

    def go(self, to: float, seconds: float):
        self._a, self._b, self._t0, self._takes = self.alpha, to, time.perf_counter(), seconds
        self._timer.start()

    def gone(self):
        self._timer.stop()
        self.hide()
        self.deleteLater()

    def _step(self):
        x = (time.perf_counter() - self._t0) / self._takes if self._takes > 0 else 1.0
        self.alpha = self._a + (self._b - self._a) * _ease(x)
        if x >= 1:
            self._timer.stop()
        self.setVisible(self.alpha > .002)
        self.update()

    def paintEvent(self, _e):
        if not self.picture.isNull():
            p = QPainter(self)
            p.setOpacity(self.alpha)
            p.drawPixmap(self.origin - self.mapToGlobal(QPoint(0, 0)), self.picture)


class Bare(QObject):
    ended = Signal()

    def __init__(self, window: QWidget, page, view):
        super().__init__(window)
        self.window, self.page, self.view, self.scene = window, page, view, view.scene
        self.ending = False
        self.on = False
        self._front: list[QWidget] = []
        self._holder: QWidget | None = None
        self._veil: Veil | None = None
        self._focus: QWidget | None = None
        self._filled = False
        self._angle_at = 0.0
        self._kind = -1
        self._timer = QTimer(self, interval=50, timeout=self._step)
        self._last = QTimer(self, singleShot=True, timeout=self._over)

    # ---- in
    def begin(self, fill: bool):
        w, v, s = self.window, self.view, self.scene
        self.on, v.bare = True, self
        calm = access.calm()
        self._focus = QApplication.focusWidget()
        self._front = [c for c in self._children() if c.isVisibleTo(s)]
        was = s.seen()
        self._veil = Veil(w)
        self._veil.put(self._picture(), w.mapToGlobal(QPoint(0, 0)))
        for p in (self.page.qpanel, self.page.fxpanel):
            if p is not None and p.is_open:
                p.close_panel()
        s.setFocus(Qt.OtherFocusReason)
        for c in self._front:
            c.hide()
        self._lift()
        s.look_from(was)
        self._veil.setGeometry(w.rect())
        self._veil.show()
        self._veil.raise_()
        if fill:
            self._filled = True
            w._saver_fill()
            self.resized()
        s.look_at(None, 0.0 if calm else OPENS)
        self._veil.go(0.0, .25 if calm else FADE)
        QApplication.setOverrideCursor(Qt.BlankCursor)
        self._kind = s.director.kind
        self._angle_at = time.monotonic() - ANGLE + 2.5
        self.page.player.songChanged.connect(self._on_song)
        self._timer.start()

    def _children(self) -> list[QWidget]:
        return [c for c in self.scene.children() if isinstance(c, QWidget) and not c.isWindow()]

    def _lift(self):
        """Out of its place, over everything in the window."""
        s, w = self.scene, self.window
        self._holder = QWidget()
        self._holder.setSizePolicy(s.sizePolicy())
        lay = self.view.layout()
        i = lay.indexOf(s)
        s.moving = True
        lay.removeWidget(s)
        lay.insertWidget(i, self._holder, 1)
        self._holder.show()
        s.setParent(w)
        s.setGeometry(w.rect())
        s.show()
        s.raise_()
        s.moving = False

    def _lower(self):
        s, lay = self.scene, self.view.layout()
        i = lay.indexOf(self._holder)
        s.moving = True
        lay.removeWidget(self._holder)
        self._holder.hide()
        lay.insertWidget(i, s, 1)
        s.show()
        s.moving = False
        self._holder.deleteLater()
        self._holder = None
        lay.activate()

    def resized(self):
        if self.on and self._holder is not None:
            self.scene.setGeometry(self.window.rect())
            self._veil.setGeometry(self.window.rect())

    def _picture(self) -> QPixmap:
        """All that's in front of the scene or beside it."""
        w, s = self.window, self.scene
        dpr = w.devicePixelRatioF()
        pm = QPixmap(w.size() * dpr)
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        hole = QRect((self._holder or s).mapTo(w, QPoint(0, 0)), (self._holder or s).size())
        for c in (w.menuBar(), w.tabs, w.statusBar(), getattr(self.view, "bar", None)):
            if c is not None and c.isVisible():
                at = c.mapTo(w, QPoint(0, 0))
                p.fillRect(QRect(at, c.size()), QColor("#070812"))
                p.drawPixmap(at, c.grab())
        p.setClipRect(hole)
        for c in self._children():
            if c in self._front:
                c.render(p, hole.topLeft() + c.pos(), QRegion(), QWidget.RenderFlag.DrawChildren)
        p.setClipping(False)
        for c in (self.page.qpanel, self.page.fxpanel):
            if c is not None and c.isVisible() and c.is_open:
                p.drawPixmap(c.mapTo(w, QPoint(0, 0)), c.grab())
        p.end()
        return pm

    # ---- meanwhile
    def _step(self):
        now, s = time.monotonic(), self.scene
        for c in self._children():              # something that wants to be seen (a scan has begun): later
            if c.isVisibleTo(s):
                c.hide()
                if c not in self._front:
                    self._front.append(c)
        if self.ending or access.calm():
            return
        pl = self.page.player
        t = now - self._angle_at
        beat = pl.playing and not pl.paused and time.perf_counter() - s.pulse.beat_at < .12
        if t > ANGLE and (beat or t > ANGLE + (8 if pl.playing and not pl.paused else 14)):
            s.director.next(4.6)
            self._angle_at = now

    def _on_song(self, *_):
        r = self.page.player.now()
        if r is None or access.calm() or type(self.view).__name__ == "NowStage":    # that does it by itself
            return
        c = QColor(r.color) if r.color else QColor()
        self.scene.colour(c if c.isValid() else None)
        self.scene.wave(1.5)
        self.scene.director.next(4.0)
        self._angle_at = time.monotonic()

    # ---- out
    def end(self, at_once: bool = False):
        if not self.on:
            return
        if at_once or not self.window.isVisible() or access.calm():
            self._over()
            return
        if self.ending:
            return
        self.ending = True
        w, s = self.window, self.scene
        was = s.seen()
        self._unfill()
        self.resized()
        s.look_from(was)
        lay = self.view.layout()
        lay.activate()
        hole = QRect(self._holder.mapToGlobal(QPoint(0, 0)), self._holder.size())
        s.look_at(hole, BACK)
        s.director.go(self._kind, 3.4)
        self._veil.put(self._picture(), w.mapToGlobal(QPoint(0, 0)))
        self._veil.raise_()
        self._veil.go(1.0, BACK)
        self._last.start(round(BACK * 1000) + 40)

    def hurry(self):
        if self.on and self.ending:
            self._over()

    def _unfill(self):
        if self._filled:
            self._filled = False
            self.window._saver_unfill()

    def _over(self):
        """Everything is where it was."""
        if not self.on:
            return
        self.on = False
        self._timer.stop()
        self._last.stop()
        s, v = self.scene, self.view
        self.page.player.songChanged.disconnect(self._on_song)
        self._unfill()
        s.director.go(self._kind, 3.4)
        self._lower()
        s.look_at(None, 0.0)
        v.bare = None
        for c in self._front:
            c.show()
        v._place()
        v.back_from_bare()
        self._veil.gone()
        QApplication.restoreOverrideCursor()
        f = self._focus
        try:
            if f is not None and f.isVisible():
                f.setFocus(Qt.OtherFocusReason)
        except RuntimeError:        # it's gone
            pass
        self._front = []
        self.ended.emit()

