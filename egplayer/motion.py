"""How Lyrelight moves, after Windows 11: four durations, three curves, and the few kinds of movement the app is made of.

- Pages: the old page goes at once; the new one, there at once to be used, fades in from what is behind it while it comes up
  a little. The two are never seen together (where pages are see-through, as in Settings, that smeared).
- Pop-ups: menus, lists of combo boxes and tooltips fade in, menus dropping a few pixels into place.
- Scrolling: a turn of the mouse wheel glides lists and pages to where the turn would have taken them.
- Values: a number that moves to where it's sent from where it is (for hover fades, sliding marks).

Nothing waits for an animation: what's new can be used at once, and a key, a click or the wheel finishes whatever is still
moving. Nothing moves with less motion (Settings, or Windows' animation effects off), and no timer runs while nothing moves.
"""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPoint, QPointF, QRect, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QPainter, QPalette, QPixmap, QRegion
from PySide6.QtWidgets import (QAbstractItemView, QAbstractScrollArea, QApplication, QMenu, QPlainTextEdit, QScrollBar,
                               QStackedWidget, QWidget)

from . import access

FASTER, FAST, NORMAL, SLOW = 83, 167, 250, 333     # ms: hover and fades; small things and leaving; panels and pages; the largest
PACES = {"slow": 1.5, "usual": 1.0, "quick": .65}
ENTER = (0.0, 0.0, 0.0, 1.0)       # comes in fast and settles
MOVE = (.55, .55, 0.0, 1.0)        # from one place to another
EXIT = (1.0, 0.0, 1.0, 1.0)        # gets out of the way, faster and faster
FADE = None                         # opacity: evenly


def on() -> bool:
    """Whether anything should move."""
    return not access.calm()


def ms(usual: int) -> int:
    """A duration at the chosen pace."""
    return max(1, round(usual * PACES.get(access.pace(), 1.0)))


_curves: dict = {}


def curve(points) -> QEasingCurve:
    if points not in _curves:
        if points is None:
            c = QEasingCurve(QEasingCurve.Linear)
        else:
            c = QEasingCurve(QEasingCurve.BezierSpline)
            c.addCubicBezierSegment(QPointF(points[0], points[1]), QPointF(points[2], points[3]), QPointF(1, 1))
        _curves[points] = c
    return _curves[points]


def ease(points, t: float) -> float:
    return curve(points).valueForProgress(max(0.0, min(1.0, t)))


class Value(QObject):
    """A number that moves to where it's sent, from wherever it is at that moment; `changed` runs on every step."""

    def __init__(self, parent: QObject, changed, start: float = 0.0):
        super().__init__(parent)
        self._v, self._changed = float(start), changed
        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._step)
        self.target = float(start)

    @property
    def value(self) -> float:
        return self._v

    def _step(self, v):
        self._v = float(v)
        self._changed()

    def to(self, target: float, duration: int = NORMAL, points=MOVE):
        target = float(target)
        if target == self.target and (self._anim.state() == QVariantAnimation.Running or self._v == target):
            return
        self.target = target
        self._anim.stop()
        if not on() or duration <= 0:
            self.jump(target)
            return
        self._anim.setStartValue(self._v)
        self._anim.setEndValue(target)
        self._anim.setDuration(ms(duration))
        self._anim.setEasingCurve(curve(points))
        self._anim.start()

    def jump(self, v: float):
        self._anim.stop()
        self._v = self.target = float(v)
        self._changed()

    @property
    def moving(self) -> bool:
        return self._anim.state() == QVariantAnimation.Running


# ------------------------------------------------------------------------------------------------------------- pages
def _backdrop(stack: QStackedWidget) -> QPixmap:
    """What shows where the stack is when it has no page: the backgrounds of the stack and of everything it sits in."""
    dpr = stack.devicePixelRatioF()
    pm = QPixmap(QSize(max(1, round(stack.width() * dpr)), max(1, round(stack.height() * dpr))))
    pm.setDevicePixelRatio(dpr)
    pm.fill(stack.palette().color(QPalette.Window))
    chain, w = [], stack
    while w is not None:
        chain.append(w)
        if w.isWindow():
            break
        w = w.parentWidget()
    p = QPainter(pm)
    for w in reversed(chain):          # from the window in; each one by itself, without what is in it
        at = stack.mapTo(w, QPoint(0, 0))
        w.render(p, QPoint(0, 0), QRegion(QRect(at, stack.size())), QWidget.RenderFlag.DrawWindowBackground)
    p.end()
    return pm


class _Cover(QWidget):
    """What is behind the new page, over it while it fades away: the page fades in."""

    def __init__(self, stack: QStackedWidget, picture: QPixmap):
        super().__init__(stack)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.picture, self.alpha = picture, 1.0
        self.setGeometry(stack.rect())
        self.show()
        self.raise_()

    def paintEvent(self, _e):
        if self.alpha > 0:
            p = QPainter(self)
            p.setOpacity(self.alpha)
            p.drawPixmap(0, 0, self.picture)


class _Pages(QObject):
    def __init__(self, stack: QStackedWidget, rise: int):
        super().__init__(stack)
        self.stack, self.rise = stack, rise
        self.last = stack.currentWidget()
        self.cover: _Cover | None = None
        self.page: QWidget | None = None
        self.home = QPoint()
        self.anim = QVariantAnimation(self)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.valueChanged.connect(self._step)
        self.anim.finished.connect(self.end)
        stack.currentChanged.connect(self._changed)
        stack.installEventFilter(self)

    def before(self):
        """Just before the page changes: whatever still moves is done."""
        self.end()

    def _changed(self, _i):
        old, new = self.last, self.stack.currentWidget()
        self.last = new
        self.end()
        s = self.stack
        if not on() or old is None or new is None or old is new or not s.isVisible() or s.width() < 40 or s.height() < 40:
            return
        picture = _backdrop(s)
        if picture.isNull():
            return
        self.cover = _Cover(s, picture)
        self.page, self.home = new, new.pos()
        self.anim.setDuration(ms(NORMAL))
        QApplication.instance().installEventFilter(self)
        self._step(0.0)
        self.anim.start()

    def _step(self, v):
        if self.cover is None:
            return
        t = float(v) * NORMAL           # ms, at the usual pace
        self.cover.alpha = max(0.0, 1.0 - t / FAST)
        self.cover.update()
        if self.rise and self.page is not None:
            self.page.move(self.home.x(), self.home.y() + round(self.rise * (1.0 - ease(ENTER, t / NORMAL))))

    def end(self):
        """Whatever still moves is where it belongs at once."""
        if self.cover is None:
            return
        QApplication.instance().removeEventFilter(self)
        self.anim.stop()
        cover, self.cover = self.cover, None
        cover.hide()
        cover.deleteLater()
        if self.page is not None and self.rise:
            self.page.move(self.home)
        self.page = None

    def eventFilter(self, o, e):
        t = e.type()
        if o is self.stack:
            if t in (QEvent.Resize, QEvent.Hide) and self.cover is not None:
                self.end()
        elif self.cover is not None and t in (QEvent.KeyPress, QEvent.MouseButtonPress, QEvent.Wheel):
            self.end()
        return False


def pages(stack: QStackedWidget, rise: int = 12) -> QStackedWidget:
    """The stack's new page fades in and comes up `rise` pixels. Returns the stack."""
    h = _Pages(stack, rise)
    by_index, by_widget = stack.setCurrentIndex, stack.setCurrentWidget

    def set_index(i: int):
        if i != stack.currentIndex():
            h.before()
        by_index(i)

    def set_widget(w: QWidget):
        if w is not stack.currentWidget():
            h.before()
        by_widget(w)
    stack.setCurrentIndex, stack.setCurrentWidget = set_index, set_widget
    return stack


# ------------------------------------------------------------------------------------------- pop-ups and scrolling
class _Glide(QObject):
    """One scroll bar on its way to where the wheel sent it."""

    def __init__(self, bar: QScrollBar):
        super().__init__(bar)
        self.bar = bar
        self.target = bar.value()
        self.setting = False
        self.anim = QVariantAnimation(self)
        self.anim.setEasingCurve(curve(ENTER))
        self.anim.valueChanged.connect(self._step)
        bar.valueChanged.connect(self._moved)
        bar.sliderPressed.connect(self.stop)
        bar.rangeChanged.connect(lambda *_: self.anim.state() == QVariantAnimation.Running and self._clamp())

    def go(self, start: int, target: int):
        self.target = target
        self.anim.stop()
        self.anim.setStartValue(float(start))
        self.anim.setEndValue(float(target))
        self.anim.setDuration(ms(NORMAL))
        self.anim.start()

    def _step(self, v):
        self.setting = True
        self.bar.setValue(round(float(v)))
        self.setting = False

    def _moved(self, _v):
        if not self.setting and self.anim.state() == QVariantAnimation.Running:
            self.stop()      # moved some other way (a key, a jump to a song): that wins

    def _clamp(self):
        t = max(self.bar.minimum(), min(self.bar.maximum(), self.target))
        if t != self.target:
            self.go(self.bar.value(), t)

    def stop(self):
        self.anim.stop()
        self.target = self.bar.value()

    @property
    def running(self) -> bool:
        return self.anim.state() == QVariantAnimation.Running


class _Watch(QObject):
    """Watches the whole application: pop-ups as they open (round corners, fading in) and the mouse wheel over scrolling areas."""

    def __init__(self, app: QApplication, frame):
        super().__init__(app)
        self._frame = frame
        self._busy = False
        # Qt's own menu and tooltip effects would fight these (and they copy the screen to do it)
        for fx in (Qt.UI_AnimateMenu, Qt.UI_FadeMenu, Qt.UI_AnimateCombo, Qt.UI_AnimateTooltip, Qt.UI_FadeTooltip):
            QApplication.setEffectEnabled(fx, False)
        app.installEventFilter(self)

    def eventFilter(self, o, e):
        t = e.type()
        if t == QEvent.Show and o.isWidgetType() and o.isWindow():
            self._shown(o)
        elif t == QEvent.Wheel and not self._busy and o.isWidgetType():
            return self._wheel(o, e)
        return False

    # ---- windows and pop-ups
    def _shown(self, w: QWidget):
        kind = w.windowType()
        try:
            self._frame(w)
        except Exception:
            pass
        if kind not in (Qt.Popup, Qt.ToolTip) or not on() or w.property("eg_still"):
            return
        menu = isinstance(w, QMenu)
        drop = 6 if menu else 0
        was = w.findChild(QVariantAnimation, "egPopIn", Qt.FindDirectChildrenOnly)
        if was is not None:     # shown again before it had finished coming in
            was.stop()
        w.setWindowOpacity(0.0)
        home = w.pos()
        if drop:
            w.move(home.x(), home.y() - drop)
        anim = QVariantAnimation(w)
        anim.setObjectName("egPopIn")
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setDuration(ms(FAST if menu else FASTER))

        def step(v, w=w, home=home, drop=drop):
            v = float(v)
            w.setWindowOpacity(min(1.0, v / .6) if drop else v)
            if drop:
                w.move(home.x(), home.y() - round(drop * (1.0 - ease(ENTER, v))))

        def done(w=w, home=home, drop=drop):
            w.setWindowOpacity(1.0)
            if drop:
                w.move(home)
        anim.valueChanged.connect(step)
        anim.finished.connect(done)
        anim.start(QVariantAnimation.DeleteWhenStopped)

    # ---- the wheel
    def _wheel(self, o: QWidget, e) -> bool:
        area = o.parentWidget()
        if not isinstance(area, QAbstractScrollArea) or area.viewport() is not o or isinstance(area, QPlainTextEdit):
            return False
        if (not access.smooth_scrolling() or e.modifiers() & (Qt.ControlModifier | Qt.AltModifier)
                or not e.pixelDelta().isNull() or e.phase() != Qt.NoScrollPhase or area.property("eg_steps")):
            return False          # a touchpad glides by itself; Ctrl+wheel zooms
        if isinstance(area, QAbstractItemView):
            if area.verticalScrollMode() != QAbstractItemView.ScrollPerPixel:
                area.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
            if area.horizontalScrollMode() != QAbstractItemView.ScrollPerPixel:
                area.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        bars = [b for b in (area.verticalScrollBar(), area.horizontalScrollBar()) if b is not None]
        glides = [self._glide(b) for b in bars]
        now = [b.value() for b in bars]
        # where Qt would take it, counted on from where the last turn was going
        for b, g in zip(bars, glides):
            b.blockSignals(True)
            b.setValue(g.target if g.running else b.value())
        self._busy = True
        try:
            QApplication.sendEvent(o, e)
        finally:
            self._busy = False
        wanted = [b.value() for b in bars]
        for b, v in zip(bars, now):
            b.setValue(v)
            b.blockSignals(False)
        moved = False
        for b, g, v, w in zip(bars, glides, now, wanted):
            if w != (g.target if g.running else v):
                g.go(v, w)
                moved = True
        if not moved and not e.isAccepted():
            return False         # at the end: the area around may scroll instead
        return True

    def _glide(self, bar: QScrollBar) -> _Glide:
        g = bar.findChild(_Glide, options=Qt.FindDirectChildrenOnly)
        return g if g is not None else _Glide(bar)


_watch: _Watch | None = None


def install(app: QApplication, frame=lambda w: None):
    """Once, before the first window: `frame(window)` colours each window's frame as it opens."""
    global _watch
    if _watch is None:
        _watch = _Watch(app, frame)
