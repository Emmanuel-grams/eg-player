"""Movie mode: nothing but the film, with controls that fade in over the picture when the mouse moves."""
from __future__ import annotations

import math
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap)
from PySide6.QtWidgets import (QAbstractButton, QApplication, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QPushButton, QSlider, QVBoxLayout, QWidget)

from . import access, media, sources, theme

REST_AFTER = 6.0         # paused this long: the title screen
STEPS = 120              # preview pictures along the seek bar


def clock(sec: float) -> str:
    s = max(0, int(sec + 0.5))
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def spoken_length(sec: float) -> str:
    m = int(round(sec / 60))
    return f"{m // 60} h {m % 60} min" if m >= 60 else f"{max(1, m)} min"


def spoken_time(sec: float) -> str:
    s = max(0, int(sec + 0.5))
    parts = [f"{n} {w}{'' if n == 1 else 's'}" for n, w in ((s // 3600, "hour"), (s // 60 % 60, "minute"), (s % 60, "second")) if n]
    return " ".join(parts) or "0 seconds"


def ease(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


class SeekPreview(QObject):
    """Pictures for the moment under the pointer on the seek bar. Only the latest wish is worked on."""

    ready = Signal(int, object)  # step, QImage

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="seek")
        self._token = 0
        self._path, self._duration = "", 0.0
        self.images: OrderedDict[int, QPixmap] = OrderedDict()
        self._busy: set[int] = set()
        self.ready.connect(self._store)

    def set_video(self, path: str, duration: float):
        if (path, duration) != (self._path, self._duration):
            self._token += 1
            self._path, self._duration = path, duration
            self.images.clear()
            self._busy.clear()

    @property
    def steps(self) -> int:
        return max(1, min(STEPS, int(self._duration)))

    def step_at(self, t: float) -> int:
        return max(0, min(self.steps - 1, int(t / self._duration * self.steps))) if self._duration > 0 else 0

    def want(self, t: float):
        if self._duration < 2 or not self._path:
            return
        i = self.step_at(t)
        if i in self.images or i in self._busy:
            return
        self._token += 1
        self._busy.add(i)
        self._pool.submit(self._work, self._token, self._path, self._duration, i, (i + 0.5) * self._duration / self.steps)

    def _work(self, token, path, duration, i, t):  # thread
        if token != self._token and token < self._token - 1:  # the pointer is long past it
            self._busy.discard(i)
            return
        img = media.preview_frame(path, t, duration)
        if path == self._path:
            try:
                self.ready.emit(i, img)
            except RuntimeError:
                pass

    def _store(self, i, img):
        self._busy.discard(i)
        if not img.isNull():
            self.images[i] = QPixmap.fromImage(img)
            while len(self.images) > 160:
                self.images.popitem(last=False)
            self.parent().update()

    def shutdown(self):
        self._token += 10
        self._pool.shutdown(wait=False, cancel_futures=True)


def _ring(w: QWidget):
    p = QPainter(w)
    p.setRenderHint(QPainter.Antialiasing)
    r = QRectF(w.rect()).adjusted(2, 2, -2, -2)
    for width, color in ((4.5, QColor(0, 0, 0, 200)), (2.5, QColor(theme.ACCENT if theme.HIGH else "#ffffff"))):
        p.setPen(QPen(color, width))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(r, 7, 7)
    p.end()


class _Spot(QAbstractButton):
    """A button for the keyboard and for screen readers where the controls draw one. The mouse goes past it."""

    def __init__(self, owner: "MovieControls", name: str):
        super().__init__(owner)
        self.owner, self.name = owner, name
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.TabFocus)
        self.clicked.connect(lambda: owner._click(name))

    def paintEvent(self, _e):
        if self.hasFocus():
            _ring(self)

    def focusInEvent(self, e):
        super().focusInEvent(e)
        self.owner.wake()
        self.owner.touched.emit()

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        self.owner.wake()


class _Slide(QSlider):
    """The same for the two bars."""

    def __init__(self, owner: "MovieControls", name: str):
        super().__init__(Qt.Horizontal, owner)
        self.owner, self.name = owner, name
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.TabFocus)

    paintEvent = _Spot.paintEvent

    def focusInEvent(self, e):
        super().focusInEvent(e)
        self.owner.wake()

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        self.owner.wake()


class MovieControls(QWidget):
    """One widget over the whole picture. It draws the controls itself, so everything can fade together."""

    playToggled = Signal()
    skipRequested = Signal(int)
    seekRequested = Signal(float)
    scrubStarted = Signal()
    scrubEnded = Signal()
    nextRequested = Signal()
    previousRequested = Signal()
    backRequested = Signal()
    volumeRequested = Signal(int)
    muteToggled = Signal()
    queueRequested = Signal()
    enhanceRequested = Signal()
    chaptersRequested = Signal(QPoint)
    miniRequested = Signal()
    saverRequested = Signal()
    tracksRequested = Signal(QPoint)
    speedRequested = Signal(QPoint)
    fullscreenToggled = Signal()
    menuRequested = Signal(QPoint)
    filesDropped = Signal(list)
    blackReached = Signal()
    touched = Signal()

    def __init__(self, viewer):
        super().__init__(viewer)
        self.v = viewer
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAcceptDrops(True)
        self.active = False
        # what it shows
        self.title = ""
        self.subtitle = ""
        self.pos = 0.0
        self.duration = 0.0
        self.paused = True
        self.ended = False
        self.volume = 100
        self.muted = False
        self.speed = 1.0
        self.has_next = False
        self.has_previous = False
        self.queued = 0
        self.ticks: list[float] = []
        self.subs_on = False
        self.enhanced = False
        self.sleep_text = ""
        self.compact = False       # the mini player
        self.hold = False          # a panel is open: the controls stay
        self.inset = 0             # width taken by the queue panel on the right
        self.still = False         # the "Up next" card shows: no title screen
        self.hide_after = 2.0      # seconds without the mouse moving
        self._hid_at = self._ended_at = 0.0
        self._hidden_from = None   # where a click on empty space hid the controls
        self.skip = 10
        # motion
        self._alpha = 0.0
        self._rest = 0.0
        self._black, self._black_to, self._black_speed = 0.0, 0.0, 2.0
        self._card_from = 0.0
        self._card = ("", "")
        self._pulse: tuple[str, float] | None = None
        self._bar = 0.0
        self._vol = 0.0
        self._last_move = 0.0
        self._last_pos: QPointF | None = None
        self._paused_at = 0.0
        self._tick_at = time.monotonic()
        self._anim = QTimer(self, interval=15, timeout=self._step)
        self._idle = QTimer(self, interval=250, timeout=self._check_idle)
        # mouse
        self._hover = ""
        self._hover_x: float | None = None
        self._drag = ""
        self._press: QPointF | None = None
        self.preview = SeekPreview(self)
        self._spots: dict[str, QWidget] = {}
        for name in ("play", "back", "forward", "previous", "next", "volume", "slider", "bar", "speed", "chapters", "queue", "enhance",
                     "tracks", "saver", "mini", "full", "exit"):
            w = _Slide(self, name) if name in ("slider", "bar") else _Spot(self, name)
            self._spots[name] = w
        self._spots["slider"].setAccessibleName("Volume")
        self._spots["slider"].setRange(0, 100)
        self._spots["slider"].setSingleStep(5)
        self._spots["slider"].valueChanged.connect(self.volumeRequested.emit)
        self._spots["bar"].valueChanged.connect(lambda t: self.seekRequested.emit(float(t)))
        access.make_keyboard(self)
        viewer.installEventFilter(self)
        self.hide()

    def eventFilter(self, obj, e):
        if e.type() == QEvent.Resize and self.active:
            self.setGeometry(self.v.rect())
            self._place_spots()
        return False

    # ---------------------------------------------------------------- keyboard and screen readers
    def keyboard_at(self) -> str:
        """The control the keyboard is on, or ""."""
        f = QApplication.focusWidget()
        return getattr(f, "name", "") if f is not None and f.parent() is self else ""

    def _labels(self) -> dict[str, str]:
        return {"exit": "Back to your videos", "play": "Play again" if self.ended else "Play" if self.paused else "Pause",
                "back": f"Back {self.skip} seconds", "forward": f"Forward {self.skip} seconds", "next": "Next video",
                "previous": "Previous video", "volume": "Sound on" if self.muted else "Mute", "speed": "Speed, normal" if self.speed == 1 else f"Speed, {self.speed:g} times", "chapters": "Chapters",
                "queue": f"Queue, {self.queued} videos" if self.queued else "Queue", "enhance": "Enhancements",
                "tracks": "Sound and subtitles", "mini": "Full size" if self.compact else "Mini player", "saver": "Screen saver",
                "full": "Leave full screen" if self.window().isFullScreen() else "Full screen",
                "bar": f"Position, {spoken_time(self.pos)} of {spoken_time(self.duration)}"}

    def _place_spots(self):
        rects, labels = self._buttons(), self._labels()
        rects["bar"] = self._bar_rect().adjusted(-8, -14, 8, 14)
        for name, w in self._spots.items():
            r = rects.get(name)
            there = r is not None and (r.width() > 4 or name == "slider") and not (self.compact and name == "slider")
            if there != (not w.isHidden()):
                w.setVisible(there)
            if there:
                w.setGeometry(QRectF(r.left(), r.top(), max(116 * self._u(), r.width()) if name == "slider" else r.width(), r.height()).toRect())
            if labels.get(name, w.accessibleName()) != w.accessibleName() and not (name == "bar" and w.hasFocus()):
                w.setAccessibleName(labels[name])
        for name, value, high in (("slider", self.volume, 100), ("bar", int(self.pos), max(1, int(self.duration)))):
            w = self._spots[name]
            if w.isSliderDown() or (name == "bar" and w.hasFocus() and not self.paused and abs(w.value() - value) < 4):
                continue  # a screen reader would read out every second
            w.blockSignals(True)
            w.setRange(0, high)
            if name == "bar":
                w.setSingleStep(self.skip)
                w.setPageStep(60)
            w.setValue(min(high, value))
            w.blockSignals(False)

    # ---------------------------------------------------------------- in and out
    def enter(self):
        self.active = True
        self.setGeometry(self.v.rect())
        self.show()
        self.raise_()
        self._alpha, self._rest, self._card_from = 0.0, 0.0, 0.0
        self._black, self._black_to, self._black_speed = 1.0, 0.0, 1.4
        self._last_pos = None
        self._last_move = time.monotonic() - (self.hide_after if self.hide_after < 1e6 else 0)
        self._paused_at = time.monotonic()
        self._idle.start()
        self._place_spots()
        self._run()

    def leave(self):
        self.active = False
        self._idle.stop()
        self._anim.stop()
        self._drag = ""
        self.unsetCursor()
        self.hide()

    def shutdown(self):
        self.leave()
        self.preview.shutdown()

    def fade_to_black(self):
        self._black_to, self._black_speed = 1.0, 3.2
        self._run()

    def fade_in(self):
        self._black_to, self._black_speed = 0.0, 1.6
        self._run()

    def show_card(self, title: str, sub: str = ""):
        """The title, for a few seconds, like at the start of a film."""
        access.announce(self, f"{title}. {sub}" if sub else title)
        self._card, self._card_from = (title, sub), time.monotonic() + 0.3
        self._run()

    def pulse(self, what: str):
        if what in ("back", "forward"):
            access.announce(self, spoken_time(self.pos))
        elif what.endswith("%"):
            access.announce(self, f"Volume {what}")
        if not access.calm():
            self._pulse = (what, time.monotonic())
        self._run()

    def wake(self):
        self._last_move = time.monotonic()
        self._paused_at = time.monotonic()
        self._run()

    # ---------------------------------------------------------------- state from the player
    def set_time(self, pos: float, duration: float):
        shown = self._alpha > 0 or self._rest > 0
        before = (int(self.pos), round(self._t_to_x(self.pos)))
        self.pos, self.duration = pos, duration
        if shown and (int(pos), round(self._t_to_x(pos))) != before:
            self.update()

    def set_paused(self, paused: bool):
        if paused != self.paused:
            self.paused = paused
            self._paused_at = time.monotonic()
            self._run()

    def refresh(self):
        if self.active:
            self._place_spots()
            self._run()
            self.update()

    # ---------------------------------------------------------------- animation
    def _visible_target(self) -> bool:
        now = time.monotonic()
        still = now - self._last_move  # also over a button: resting there isn't a reason to stay
        if bool(self._drag) or self.hold or still < self.hide_after:
            return True
        if self._hid_at > max(self._last_move, self._ended_at):
            return False
        return self.ended and now - self._ended_at < max(4.0, self.hide_after) or bool(self.keyboard_at()) and still < max(10.0, self.hide_after)

    def hide_controls(self, at: QPointF | None = None):
        """At once. `at`: where the mouse is; a trembling hand there doesn't bring them back."""
        now = time.monotonic()
        self._hid_at, self._last_move, self._hidden_from = now, now - max(60.0, self.hide_after), at
        self._hover, self._hover_x = "", None
        self._run()
        self.setCursor(Qt.BlankCursor)

    def set_ended(self, ended: bool):
        if ended and not self.ended:
            self._ended_at = time.monotonic()
        self.ended = ended

    def _in_bottom(self, pos: QPointF) -> bool:
        return pos.y() > self.height() - 150 * self._u()

    def _resting(self) -> bool:
        return (self.paused and not self.ended and not self.compact and not self.hold and not self._drag and not self.still
                and time.monotonic() - max(self._paused_at, self._last_move) > REST_AFTER)

    def _check_idle(self):
        show = self._visible_target()
        self.setCursor(Qt.ArrowCursor if show or self._resting() else Qt.BlankCursor)
        if (show and not self._resting()) != (self._alpha > 0.5) or self._resting() != (self._rest > 0.5):
            self._run()

    def _run(self):
        if self.active and not self._anim.isActive():
            self._tick_at = time.monotonic()
            self._anim.start()

    def _step(self):
        now = time.monotonic()
        dt = min(0.05, now - self._tick_at)
        self._tick_at = now

        at = self.keyboard_at()

        def toward(v, target, speed):
            return min(target, v + dt * speed) if v < target else max(target, v - dt * speed)
        resting = self._resting()
        show = self._visible_target() and not resting
        self._alpha = toward(self._alpha, 1.0 if show else 0.0, 6.0 if show else 2.6)
        self._rest = toward(self._rest, 1.0 if resting else 0.0, 1.5 if resting else 5.0)
        was = self._black
        self._black = toward(self._black, self._black_to, self._black_speed)
        self._bar = toward(self._bar, 1.0 if self._hover == "bar" or self._drag == "bar" or at == "bar" else 0.0, 7.0)
        self._vol = toward(self._vol, 1.0 if self._hover in ("volume", "slider") or self._drag == "slider"
                           or at in ("volume", "slider") else 0.0, 1000.0 if access.calm() else 6.0)
        self._place_spots()
        if self._pulse and now - self._pulse[1] > 0.6:
            self._pulse = None
        card = self._card_from and now - self._card_from < 4.6
        if not card:
            self._card_from = 0.0
        self.update()
        if self._black >= 1.0 > was:
            self.blackReached.emit()
        settled = (self._alpha in (0.0, 1.0) and self._rest in (0.0, 1.0) and self._black == self._black_to
                   and not self._pulse and not card and self._bar in (0.0, 1.0) and self._vol in (0.0, 1.0))
        if settled and (self._alpha == 1.0) == show and (self._rest == 1.0) == resting:
            self._anim.stop()

    # ---------------------------------------------------------------- layout
    def _u(self) -> float:
        if self.compact:
            return 0.55
        return max(0.72, min(1.7, min(self.height() / 900, self.width() / 1300)))

    def _bar_rect(self) -> QRectF:
        u = self._u()
        m = 46 * u
        if self.compact:
            return QRectF(14, self.height() - 20, max(50.0, self.width() - 28), 3)
        return QRectF(m, self.height() - 112 * u, max(50.0, self.width() - self.inset - 2 * m - 84 * u), 4 * u)

    def _t_to_x(self, t: float) -> float:
        b = self._bar_rect()
        return b.left() + b.width() * max(0.0, min(1.0, t / self.duration)) if self.duration > 0 else b.left()

    def _x_to_t(self, x: float) -> float:
        b = self._bar_rect()
        return max(0.0, min(1.0, (x - b.left()) / b.width())) * self.duration

    def _buttons(self) -> dict[str, QRectF]:
        u = self._u()
        if self.compact:
            s, c = 46.0, QPointF(self.width() / 2, self.height() / 2)
            out = {name: QRectF(c.x() + dx * 62 - s / 2, c.y() - s / 2, s, s) for name, dx in (("back", -1), ("play", 0), ("forward", 1))}
            out["mini"] = QRectF(self.width() - 46, 6, 40, 40)
            out["exit"] = QRectF(6, 6, 40, 40)
            out["slider"] = QRectF(0, 0, 0, 0)
            return out
        s, y = 54 * u, self.height() - 80 * u
        left = [n for n in ("play", "back", "forward", "previous", "next", "volume")
                if not (n == "next" and not self.has_next) and not (n == "previous" and not self.has_previous)]
        right = [n for n in ("full", "mini", "saver", "tracks", "enhance", "queue", "chapters", "speed") if n != "chapters" or self.ticks]
        room = self.width() - self.inset - 76 * u
        for name in ("saver", "previous", "speed", "chapters", "mini", "enhance", "next", "queue", "back", "forward"):  # a small window has fewer
            if (len(left) + len(right)) * (s + 8 * u) + 116 * u <= room:
                break
            for side in (left, right):
                if name in side:
                    side.remove(name)
        out, x = {}, 38 * u
        for name in left:
            out[name] = QRectF(x, y, s, s)
            x += s + 8 * u
        free = room + 38 * u - x - len(right) * (s + 8 * u)
        out["slider"] = QRectF(x - 2 * u, y, max(0.0, min(116 * u, free)) * ease(self._vol), s)
        x = self.width() - self.inset - 38 * u
        for name in right:
            x -= s
            out[name] = QRectF(x, y, s, s)
            x -= 8 * u
        out["exit"] = QRectF(34 * u, 30 * u, s, s)
        return out

    def drag_at(self, p) -> bool:
        """Whether a point may move the window (the top of the picture, with Lyrelight's row hidden): not on a button"""
        return self.compact or not (self._alpha > 0.15 and self._hit(QPointF(p)))

    def _hit(self, p: QPointF) -> str:
        for name, r in self._buttons().items():
            if r.width() > 4 and r.contains(p):
                return name
        b, u = self._bar_rect(), self._u()
        if b.adjusted(-12 * u, -16 * u, 12 * u, 14 * u).contains(p):
            return "bar"
        return ""

    # ---------------------------------------------------------------- drawing
    def _font(self, px: float, weight=QFont.Normal) -> QFont:
        return theme.ui_font(max(9, int(px)), weight)

    def paintEvent(self, _e):
        if not self.active:
            return
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
        W, H, u = self.width(), self.height(), self._u()
        now = time.monotonic()
        a = ease(self._alpha)
        if a > 0:
            p.setOpacity(a)
            self._paint_controls(p, W, H, u)
        if self._card_from and not self._rest and not self.compact and now > self._card_from:
            self._paint_card(p, W, H, u, now - self._card_from)
        if self._pulse:
            self._paint_pulse(p, W, H, u, now - self._pulse[1])
        if self._rest > 0:
            self._paint_rest(p, W, H, u)
        if self._black > 0:
            p.setOpacity(1)
            p.fillRect(self.rect(), QColor(0, 0, 0, int(255 * ease(self._black))))
        p.end()

    def _paint_controls(self, p, W, H, u):
        if self.compact:
            p.fillRect(self.rect(), QColor(0, 0, 0, 120))
        if theme.HIGH:
            if not self.compact:
                p.fillRect(QRectF(0, H - 150 * u, W, 150 * u), QColor(0, 0, 0))
                p.fillRect(QRectF(0, 0, W, 108 * u), QColor(0, 0, 0))
        else:
            g = QLinearGradient(0, H - 300 * u, 0, H)
            g.setColorAt(0, QColor(0, 0, 0, 0))
            g.setColorAt(0.55, QColor(0, 0, 0, 110))
            g.setColorAt(1, QColor(0, 0, 0, 225))
            p.fillRect(QRectF(0, H - 300 * u, W, 300 * u), g)
            g = QLinearGradient(0, 0, 0, 150 * u)
            g.setColorAt(0, QColor(0, 0, 0, 165))
            g.setColorAt(1, QColor(0, 0, 0, 0))
            p.fillRect(QRectF(0, 0, W, 150 * u), g)
        W -= self.inset
        self._paint_bar(p, W, u)
        rects = self._buttons()
        for name, r in rects.items():
            if name == "slider":
                continue
            hot = self._hover == name
            grow = 1.14 if hot and not access.calm() else 1.0
            if name in ("back", "forward"):
                self._skip_icon(p, r.center(), 15.5 * u * grow, name == "forward", hot)
                continue
            glyph = {"play": "replay" if self.ended else "play" if self.paused else "pause", "next": "next", "previous": "previous",
                     "volume": "mute" if self.muted or not self.volume else "volume", "exit": "back", "queue": "playlist",
                     "full": "unfullscreen" if self.window().isFullScreen() else "fullscreen", "tracks": "cc",
                     "enhance": "enhance", "chapters": "chapters", "mini": "fullscreen" if self.compact else "mini", "saver": "saver"}.get(name)
            if name == "speed":
                p.setFont(self._font(17 * u * grow, QFont.DemiBold))
                p.setPen(QColor(255, 255, 255, 255 if hot else 225))
                p.drawText(r, Qt.AlignCenter, f"{self.speed:g}×")
                continue
            on = (name == "tracks" and self.subs_on) or (name == "enhance" and self.enhanced)
            col = QColor(theme.ACCENT) if on else QColor(255, 255, 255, 255 if hot else 225)
            if glyph in ("play", "pause", "previous", "next", "playlist"):
                self._solid_icon(p, r.center(), glyph, (15 if name == "play" else 12) * u * grow, col)
            else:
                p.setFont(theme.icon_font(int(25 * u * grow)))
                p.setPen(col)
                p.drawText(r, Qt.AlignCenter, theme.ICONS[glyph] if theme.icon_families() else glyph)
            if name == "queue" and self.queued:
                b = QRectF(r.right() - 20 * u, r.top() + 5 * u, 18 * u, 18 * u)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(theme.ACCENT))
                p.drawEllipse(b)
                p.setPen(QColor("#141414"))
                p.setFont(self._font(11 * u, QFont.Bold))
                p.drawText(b, Qt.AlignCenter, str(min(99, self.queued)))
        # volume
        s = rects["slider"]
        if s.width() > 12 * u:
            y = s.center().y()
            x0, x1 = s.left() + 6 * u, s.right() - 8 * u
            k = min(1.0, self.volume / 100)
            p.setPen(QPen(QColor(255, 255, 255, 80), 4 * u, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(x0, y), QPointF(x1, y))
            if self.volume and not self.muted:
                p.setPen(QPen(QColor(theme.ACCENT), 4 * u, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(x0, y), QPointF(x0 + (x1 - x0) * k, y))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#ffffff"))
            p.drawEllipse(QPointF(x0 + (x1 - x0) * (0 if self.muted else k), y), 7 * u, 7 * u)
        if self.compact:
            return
        if self.sleep_text:
            f = self._font(15 * u, QFont.Medium)
            p.setFont(f)
            p.setPen(QColor(255, 255, 255, 210))
            p.drawText(QRectF(W - 400 * u, 34 * u, 360 * u, 40 * u), Qt.AlignRight | Qt.AlignVCenter, self.sleep_text)
        # title in the middle
        left = max(r.right() for n, r in rects.items() if n in ("volume", "slider")) + 24 * u
        right = min(r.left() for n, r in rects.items() if n in ("speed", "chapters", "queue", "enhance", "tracks", "saver", "mini", "full")) - 24 * u
        room = 2 * min(W / 2 - left, right - W / 2)
        if room > 120 * u:
            y = rects["play"].center().y()
            box = QRectF(W / 2 - room / 2, y - 25 * u, room, 26 * u)
            f = self._font(18 * u, QFont.DemiBold)
            p.setFont(f)
            p.setPen(QColor(255, 255, 255, 240))
            if not self.subtitle:
                box.moveTop(y - 13 * u)
            p.drawText(box, Qt.AlignCenter, QFontMetricsF(f).elidedText(self.title, Qt.ElideRight, room))
            if self.subtitle:
                f = self._font(14 * u)
                p.setFont(f)
                p.setPen(QColor(255, 255, 255, 160))
                p.drawText(box.translated(0, 26 * u), Qt.AlignCenter, QFontMetricsF(f).elidedText(self.subtitle, Qt.ElideRight, room))

    def _paint_bar(self, p, W, u):
        b = self._bar_rect()
        grow = ease(self._bar)
        r = QRectF(b.left(), b.center().y() - (2 + 1.8 * grow) * u, b.width(), (4 + 3.6 * grow) * u)
        rad = r.height() / 2
        shape = QPainterPath()
        shape.addRoundedRect(r, rad, rad)
        p.fillPath(shape, QColor(255, 255, 255, 140 if theme.HIGH else 62))
        x = self._t_to_x(self.pos)
        if self._hover_x is not None and self._hover == "bar" and not self._drag and self._hover_x > x:
            h = QPainterPath()
            h.addRoundedRect(QRectF(r.left(), r.top(), min(r.right(), self._hover_x) - r.left(), r.height()), rad, rad)
            p.fillPath(h, QColor(255, 255, 255, 60))
        done = QPainterPath()
        done.addRoundedRect(QRectF(r.left(), r.top(), max(r.height(), x - r.left()), r.height()), rad, rad)
        p.fillPath(done, QColor(theme.ACCENT))
        for t in self.ticks:
            p.fillRect(QRectF(self._t_to_x(t) - 1.2 * u, r.top(), 2.4 * u, r.height()), QColor(0, 0, 0, 190))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.ACCENT))
        k = (6 + 3.4 * grow) * u
        p.drawEllipse(QPointF(x, r.center().y()), k, k)
        if self.compact:
            return
        f = self._font(16 * u, QFont.Medium)
        p.setFont(f)
        p.setPen(QColor(255, 255, 255, 225))
        left = max(0.0, self.duration - self.pos) / max(0.01, self.speed)
        p.drawText(QRectF(b.right() + 12 * u, b.center().y() - 14 * u, W - b.right() - 16 * u, 28 * u), Qt.AlignLeft | Qt.AlignVCenter,
                   clock(left) if self.duration else "")
        if (self._hover == "bar" or self._drag == "bar") and self._hover_x is not None and self.duration > 0:
            t = self._x_to_t(self._hover_x)
            pw, ph = 256 * u, 144 * u
            pm = self.preview.images.get(self.preview.step_at(t))
            if pm is not None and pm.height():
                ph = min(ph, pw * pm.height() / pm.width())
                if pm.height() > pm.width():
                    ph, pw = 190 * u, 190 * u * pm.width() / pm.height()
            cx = max(b.left() + pw / 2 - 20 * u, min(W - 26 * u - pw / 2, self._hover_x))
            box = QRectF(cx - pw / 2, r.top() - ph - 46 * u, pw, ph)
            has_picture = not self.v.vparams or bool(self.v.vparams.get("w"))
            if has_picture:
                path = QPainterPath()
                path.addRoundedRect(box, 9 * u, 9 * u)
                p.fillPath(path, QColor(12, 12, 14, 235))
                if pm is not None:
                    p.save()
                    p.setClipPath(path)
                    p.drawPixmap(box, pm, QRectF(pm.rect()))
                    p.restore()
                p.setPen(QPen(QColor(255, 255, 255, 70), 1.5 * u))
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
            p.setFont(self._font(15 * u, QFont.DemiBold))
            p.setPen(QColor(255, 255, 255, 240))
            p.drawText(QRectF(cx - 70 * u, r.top() - 40 * u, 140 * u, 26 * u), Qt.AlignCenter, clock(t))

    @staticmethod
    def _solid_icon(p, c: QPointF, what: str, r: float, col: QColor):
        p.setPen(Qt.NoPen)
        p.setBrush(col)

        def triangle(x, k):
            path = QPainterPath(QPointF(x - 0.72 * k, c.y() - k))
            path.lineTo(x + 0.95 * k, c.y())
            path.lineTo(x - 0.72 * k, c.y() + k)
            path.closeSubpath()
            p.setPen(QPen(col, k * 0.18, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))  # softly rounded corners
            p.drawPath(path)
            p.setPen(Qt.NoPen)
        if what == "play":
            triangle(c.x(), r)
        elif what == "pause":
            for x in (-0.78, 0.24):
                p.drawRoundedRect(QRectF(c.x() + x * r, c.y() - r, 0.54 * r, 2 * r), 0.14 * r, 0.14 * r)
        elif what == "next":
            triangle(c.x() - 0.22 * r, 0.9 * r)
            p.drawRoundedRect(QRectF(c.x() + 0.78 * r, c.y() - r, 0.26 * r, 2 * r), 0.1 * r, 0.1 * r)
        elif what == "previous":
            p.save()
            p.translate(2 * c.x(), 0)
            p.scale(-1, 1)
            MovieControls._solid_icon(p, c, "next", r, col)
            p.restore()
        else:  # queue: a list with a play sign
            for i, w in enumerate((1.0, 1.0, 0.42)):
                p.drawRoundedRect(QRectF(c.x() - 1.15 * r, c.y() - 0.92 * r + i * 0.78 * r, 2.3 * r * w, 0.24 * r), 0.12 * r, 0.12 * r)
            path = QPainterPath(QPointF(c.x() + 0.28 * r, c.y() + 0.36 * r))
            path.lineTo(c.x() + 1.18 * r, c.y() + 0.86 * r)
            path.lineTo(c.x() + 0.28 * r, c.y() + 1.36 * r)
            path.closeSubpath()
            p.drawPath(path)

    def _skip_icon(self, p, c: QPointF, rad: float, forward: bool, hot: bool):
        """A round arrow with the seconds inside."""
        col = QColor(255, 255, 255, 255 if hot else 225)
        p.save()
        p.translate(c)
        if not forward:
            p.scale(-1, 1)
        p.setPen(QPen(col, rad * 0.15, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(-rad, -rad, 2 * rad, 2 * rad), int(38 * 16), int(292 * 16))
        tip = QPointF(rad * math.cos(math.radians(38)), -rad * math.sin(math.radians(38)))
        path = QPainterPath(QPointF(tip.x() + rad * 0.24, tip.y() - rad * 0.42))
        path.lineTo(tip.x() + rad * 0.20, tip.y() + rad * 0.26)
        path.lineTo(tip.x() - rad * 0.46, tip.y() + rad * 0.06)
        path.closeSubpath()
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawPath(path)
        p.restore()
        p.setPen(col)
        p.setFont(self._font(rad * 0.82, QFont.Bold))
        p.drawText(QRectF(c.x() - rad, c.y() - rad * 0.92, 2 * rad, 2 * rad), Qt.AlignCenter, str(self.skip))

    def _paint_pulse(self, p, W, H, u, t):
        k = t / 0.6
        p.setOpacity(max(0.0, 1 - k) ** 1.4)
        rad = (44 + 26 * ease(k)) * u
        what = self._pulse[0]
        cx = W / 2 + (-W * 0.22 if what == "back" else W * 0.22 if what == "forward" else 0)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 150))
        p.drawEllipse(QPointF(cx, H / 2), rad, rad)
        if what in ("back", "forward"):
            self._skip_icon(p, QPointF(cx, H / 2), rad * 0.5, what == "forward", True)
            return
        p.setPen(QColor("#ffffff"))
        if what in ("play", "pause"):
            self._solid_icon(p, QPointF(cx, H / 2), what, rad * 0.36, QColor("#ffffff"))
        elif what in ("mute", "volume"):
            p.setFont(theme.icon_font(int(rad * 0.72)))
            p.drawText(QRectF(cx - rad, H / 2 - rad, 2 * rad, 2 * rad), Qt.AlignCenter, theme.ICONS[what])
        else:
            p.setFont(self._font(rad * 0.42, QFont.DemiBold))
            p.drawText(QRectF(cx - rad, H / 2 - rad, 2 * rad, 2 * rad), Qt.AlignCenter, what)

    def _paint_card(self, p, W, H, u, t):
        k = min(1.0, t / 0.7) * min(1.0, max(0.0, (4.3 - t) / 0.9))
        p.setOpacity(ease(k) * (1 - ease(self._alpha)))
        title, sub = self._card
        x, y = 60 * u, H - 150 * u - 8 * u * (1.0 if access.calm() else ease(min(1.0, t / 1.2)))
        f = self._font(46 * u, QFont.Bold)
        g = QLinearGradient(0, H - 300 * u, 0, H)
        g.setColorAt(0, QColor(0, 0, 0, 0))
        g.setColorAt(1, QColor(0, 0, 0, 170))
        p.fillRect(QRectF(0, H - 300 * u, W, 300 * u), g)
        p.setFont(f)
        p.setPen(QColor("#ffffff"))
        p.drawText(QRectF(x, y, W - 2 * x, 58 * u), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetricsF(f).elidedText(title, Qt.ElideRight, W - 2 * x))
        if sub:
            p.setFont(self._font(18 * u))
            p.setPen(QColor(255, 255, 255, 190))
            p.drawText(QRectF(x + 2, y + 56 * u, W - 2 * x, 30 * u), Qt.AlignLeft | Qt.AlignVCenter, sub)

    def _paint_rest(self, p, W, H, u):
        """Paused for a while: the film dims and shows its name."""
        k = ease(self._rest)
        p.setOpacity(k)
        g = QLinearGradient(0, 0, W * 0.85, 0)
        g.setColorAt(0, QColor(0, 0, 0, 235))
        g.setColorAt(1, QColor(0, 0, 0, 130))
        p.fillRect(self.rect(), g)
        x, room = 90 * u, W * 0.72
        f = self._font(52 * u, QFont.Bold)
        fm = QFontMetricsF(f)
        lines, rest = [], self.title
        while rest and len(lines) < 2:
            n = len(rest)
            while n > 1 and fm.horizontalAdvance(rest[:n]) > room:
                n -= 1
            cut = rest.rfind(" ", 0, n + 1) if n < len(rest) else n
            n = cut if cut > 3 else n
            lines.append(rest[:n].strip())
            rest = rest[n:].strip()
        if rest:
            lines[-1] = fm.elidedText(lines[-1] + " " + rest, Qt.ElideRight, room)
        y = H / 2 - (len(lines) * 64 * u + 70 * u) / 2 + (0 if access.calm() else 10 * u * (1 - k))
        p.setFont(self._font(18 * u))
        p.setPen(QColor(255, 255, 255, 150))
        p.drawText(QRectF(x, y - 34 * u, room, 28 * u), Qt.AlignLeft | Qt.AlignVCenter, "You're watching")
        p.setFont(f)
        p.setPen(QColor("#ffffff"))
        for ln in lines:
            p.drawText(QRectF(x, y, room + 40, 64 * u), Qt.AlignLeft | Qt.AlignVCenter, ln)
            y += 64 * u
        if self.duration > 0:
            left = max(0.0, self.duration - self.pos) / max(0.01, self.speed)
            ends = (datetime.now() + timedelta(seconds=left)).strftime("%#I:%M %p")
            p.setFont(self._font(19 * u))
            p.setPen(QColor(255, 255, 255, 190))
            p.drawText(QRectF(x, y + 10 * u, room, 30 * u), Qt.AlignLeft | Qt.AlignVCenter,
                       f"{spoken_length(self.duration)}   ·   {spoken_length(left)} left   ·   ends at {ends}")
            bar = QRectF(x, y + 58 * u, min(420 * u, room), 4 * u)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 60))
            p.drawRoundedRect(bar, 2 * u, 2 * u)
            p.setBrush(QColor(theme.ACCENT))
            p.drawRoundedRect(QRectF(bar.left(), bar.top(), bar.width() * min(1.0, self.pos / self.duration), bar.height()), 2 * u, 2 * u)

    # ---------------------------------------------------------------- mouse
    def mouseMoveEvent(self, e):
        pos = e.position()
        if self._last_pos is not None and (pos - self._last_pos).manhattanLength() < 1.5 and not self._drag:
            return  # Windows also sends moves when windows change under a still pointer
        first, self._last_pos = self._last_pos is None, pos
        if first:
            return
        if self._hidden_from is not None:
            if (pos - self._hidden_from).manhattanLength() < 16 and not self._drag:
                return
            self._hidden_from = None
        if time.monotonic() - self._last_move > 5:
            self.touched.emit()
        self._last_move = time.monotonic()
        self.setCursor(Qt.ArrowCursor)
        hover = self._hit(pos) if self._alpha > 0.15 else ""
        if self._drag == "bar":
            self._hover_x = pos.x()
            self.pos = self._x_to_t(pos.x())
            self.preview.want(self.pos)
            self.seekRequested.emit(self.pos)
        elif self._drag == "slider":
            self._set_volume(pos.x())
        else:
            self._hover_x = pos.x() if hover == "bar" else None
            if hover == "bar":
                self.preview.want(self._x_to_t(pos.x()))
        if hover != self._hover:
            self._hover = hover
            self.setCursor(Qt.PointingHandCursor if hover else Qt.ArrowCursor)
        self._run()
        self.update()

    def mousePressEvent(self, e):
        self._press = e.position()
        self.touched.emit()
        if self.keyboard_at():
            self.v.setFocus()
        if e.button() != Qt.LeftButton:
            return
        hit = self._hit(e.position()) if self._alpha > 0.15 else ""
        self._last_move = time.monotonic()
        if self.compact and not hit:  # the mini player: move it, or size it at a corner
            h, p = self.window().windowHandle(), e.position()
            x = Qt.LeftEdge if p.x() < 14 else Qt.RightEdge if p.x() > self.width() - 14 else None
            y = Qt.TopEdge if p.y() < 14 else Qt.BottomEdge if p.y() > self.height() - 14 else None
            if x is not None and y is not None:
                h.startSystemResize(x | y)
            else:
                h.startSystemMove()
            self._drag = ""
            return
        self._drag = hit or "video"
        if hit == "bar" and self.duration > 0:
            self._hover_x = e.position().x()
            self.scrubStarted.emit()
            self.pos = self._x_to_t(e.position().x())
            self.seekRequested.emit(self.pos)
        elif hit == "slider":
            self._set_volume(e.position().x())
        self._run()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.RightButton:
            self.menuRequested.emit(e.globalPosition().toPoint())
            return
        if e.button() != Qt.LeftButton:
            return
        was, self._drag = self._drag, ""
        if not was and time.monotonic() - self._hid_at < 0.6:
            return  # the end of a double click there
        hit = self._hit(e.position()) if self._alpha > 0.15 else ""
        if was == "video" and not hit and not self.compact and self._alpha > 0.4 and self._in_bottom(e.position()):
            self.hide_controls(e.position())  # a click on the empty space beside the controls
            return
        self._last_move = time.monotonic()
        if was == "bar":
            self.scrubEnded.emit()
        elif was == "video" and not hit and self._press is not None \
                and (e.position() - self._press).manhattanLength() < 12:
            self.playToggled.emit()
        elif was == hit:
            self._click(hit)
            if not self.compact and self.hide_after < 3:  # they've done what they were shown for
                self._last_move -= 0.5
        self._run()

    def _click(self, name: str):
        at = self.mapToGlobal(self._buttons()[name].center().toPoint()) if name in self._buttons() else QPoint()
        {"play": self.playToggled.emit, "back": lambda: self.skipRequested.emit(-self.skip),
         "forward": lambda: self.skipRequested.emit(self.skip),
         "next": self.nextRequested.emit, "previous": self.previousRequested.emit, "volume": self.muteToggled.emit, "exit": self.backRequested.emit,
         "enhance": self.enhanceRequested.emit, "mini": self.miniRequested.emit, "saver": self.saverRequested.emit, "chapters": lambda: self.chaptersRequested.emit(at),
         "queue": self.queueRequested.emit, "full": self.fullscreenToggled.emit,
         "tracks": lambda: self.tracksRequested.emit(at), "speed": lambda: self.speedRequested.emit(at)}.get(name, lambda: None)()

    def mouseDoubleClickEvent(self, e):
        if time.monotonic() - self._hid_at < 0.6:
            return  # the first of the two clicks has hidden the controls
        hit = self._hit(e.position()) if self._alpha > 0.15 else ""
        if e.button() == Qt.LeftButton and self.compact and not hit:
            self.miniRequested.emit()
        elif e.button() == Qt.LeftButton and not hit:
            self.playToggled.emit()  # undoes the first click
            self.fullscreenToggled.emit()
            self._drag = ""
        else:
            self.mousePressEvent(e)

    def _set_volume(self, x: float):
        s, u = self._buttons()["slider"], self._u()
        x0, x1 = s.left() + 6 * u, s.right() - 8 * u
        self.volumeRequested.emit(int(round(100 * max(0.0, min(1.0, (x - x0) / max(1.0, x1 - x0))))))

    def wheelEvent(self, e):
        d = e.angleDelta().y()
        if d:
            self.volumeRequested.emit(max(0, min(100, int(round(self.volume / 5) * 5 + (5 if d > 0 else -5)))))
            self.pulse(f"{self.volume}%")
        e.accept()

    def leaveEvent(self, e):
        self._hover, self._hover_x = "", None
        self._run()
        super().leaveEvent(e)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.filesDropped.emit(sources.dropped(e.mimeData()))
        e.acceptProposedAction()


class TracksPanel(QFrame):
    """Sound and subtitles, side by side."""

    def __init__(self, viewer):
        super().__init__(viewer)
        self.setObjectName("tracksPanel")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setCursor(Qt.ArrowCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.setSpacing(24)
        self.lists: list[QListWidget] = []
        for name in ("Sound", "Subtitles"):
            col = QVBoxLayout()
            col.setSpacing(8)
            head = QLabel(name)
            head.setObjectName("queueTitle")
            col.addWidget(head)
            lst = QListWidget()
            lst.setObjectName("tracksList")
            lst.setFocusPolicy(Qt.TabFocus)
            lst.setProperty("activates", True)
            lst.setAccessibleName(name)
            lst.setCursor(Qt.PointingHandCursor)
            lst.setMinimumWidth(220)
            lst.setVerticalScrollMode(QListWidget.ScrollPerPixel)
            lst.itemClicked.connect(lambda it: it.data(Qt.UserRole)())
            col.addWidget(lst)
            self.lists.append(lst)
            lay.addLayout(col)
        self.btn_make = QPushButton("Create captions…")
        self.btn_make.setObjectName("linkButton")
        self.btn_make.setFocusPolicy(Qt.NoFocus)
        self.btn_make.setCursor(Qt.PointingHandCursor)
        col.addWidget(self.btn_make, 0, Qt.AlignLeft)
        for i in range(2):
            lay.itemAt(i).layout().addStretch(1)
        access.make_keyboard(self)
        self.hide()

    def fill(self, columns: list[list[tuple[str, bool, object]]]):
        rows = max(len(c) for c in columns)
        for lst, items in zip(self.lists, columns):
            lst.clear()
            for label, on, action in items:
                it = QListWidgetItem(("✓   " if on else "      ") + label)
                it.setData(Qt.UserRole, action)
                it.setData(Qt.AccessibleTextRole, label + (", chosen" if on else ""))
                if on:
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                lst.addItem(it)
            lst.setFixedHeight(min(8, rows) * max(26, lst.sizeHintForRow(0)) + 6)
            lst.setFixedWidth(max(220, min(380, lst.sizeHintForColumn(0) + 24)))
            lst.setCurrentRow(next((i for i, x in enumerate(items) if x[1]), 0))
        self.layout().activate()
        self.resize(self.layout().sizeHint())

    def popup(self, at: QPoint):
        v = self.parentWidget()
        p = v.mapFromGlobal(at)
        self.move(max(10, min(v.width() - self.width() - 20, p.x() - self.width() // 2)), max(10, p.y() - self.height() - 70))
        self.show()
        self.raise_()

    def mousePressEvent(self, e):
        e.accept()

    def mouseReleaseEvent(self, e):
        e.accept()
