"""Comfort features: dimming the other monitors, sleep timer, "still watching?", subtitles when they're needed, skipping
intros and credits, and remembering the queue."""
from __future__ import annotations

import json
import os
import time

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from . import access, paths
from .segments import Segment

STILL_VIDEOS, STILL_MINUTES = 3, 90  # this many in a row, this long, without touching anything


# ------------------------------------------------------------------------------------------- other monitors
class _Shade(QWidget):
    def __init__(self, screen):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowTransparentForInput
                         | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.screen_ = screen
        self.level = 0.0
        self.target = 0.0
        self.lit_until = 0.0
        self.setGeometry(screen.geometry())
        self.setWindowOpacity(0.0)

    def paintEvent(self, _e):
        QPainter(self).fillRect(self.rect(), QColor(0, 0, 0))


class Dimmer(QObject):
    """Black, see-through windows over the other monitors. A monitor lights up again while the pointer is on it."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self._shades: list[_Shade] = []
        self._amount = 0.0
        self._timer = QTimer(self, interval=40, timeout=self._step)

    def set(self, amount: float):
        """0 … 1; 0 takes the shades away."""
        self._amount = max(0.0, min(0.97, amount))
        if self._amount and not self._shades:
            mine = self.window.screen()
            self._shades = [_Shade(s) for s in QGuiApplication.screens() if s is not mine]
        if self._shades and not self._timer.isActive():
            self._timer.start()

    @property
    def active(self) -> bool:
        return bool(self._shades)

    def _step(self):
        at, now = QCursor.pos(), time.monotonic()
        for s in self._shades:
            if s.geometry().contains(at):
                s.lit_until = now + 2.5
            s.target = 0.0 if now < s.lit_until else self._amount
            if s.level != s.target:
                d = 0.10 if s.target < s.level else 0.035
                s.level = max(s.target, s.level - d) if s.target < s.level else min(s.target, s.level + d)
                s.setWindowOpacity(s.level)
                if s.level > 0 and not s.isVisible():
                    s.show()
                elif s.level == 0 and s.isVisible() and not self._amount:
                    s.hide()
        if not self._amount and all(s.level == 0 for s in self._shades):
            for s in self._shades:
                s.close()
                s.deleteLater()
            self._shades = []
            self._timer.stop()

    def close(self):
        self._timer.stop()
        for s in self._shades:
            s.close()
            s.deleteLater()
        self._shades = []
        self._amount = 0.0


# ------------------------------------------------------------------------------------------- cards over the film
class SkipButton(QPushButton):
    """"Skip intro", bottom right over the film."""

    def __init__(self, viewer):
        super().__init__(viewer)
        self.setObjectName("skipButton")
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.lift = 60
        self.inset = 0
        viewer.installEventFilter(self)
        access.make_keyboard(self)
        self.hide()

    def offer(self, text: str):
        if not self.isVisible():
            access.announce(self, f"{text}: press S" if text.startswith("Skip") else text)
        self.setText(text)
        self.adjustSize()
        self.place()
        self.show()
        self.raise_()

    def place(self):
        v = self.parentWidget()
        self.move(max(0, v.width() - self.width() - 46 - self.inset), max(0, v.height() - self.height() - self.lift))

    def eventFilter(self, obj, e):
        if e.type() == QEvent.Resize and self.isVisible():
            self.place()
        return False


class StillCard(QFrame):
    answered = Signal(bool)

    def __init__(self, viewer):
        super().__init__(viewer)
        self.setObjectName("upNext")
        self.setCursor(Qt.ArrowCursor)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 22, 28, 20)
        lay.setSpacing(12)
        t = QLabel("Are you still watching?")
        t.setObjectName("welcomeTitle")
        t.setAlignment(Qt.AlignCenter)
        self.sub = QLabel()
        self.sub.setProperty("dim", True)
        self.sub.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)
        lay.addWidget(self.sub)
        row = QHBoxLayout()
        self.yes, self.no = QPushButton("Keep watching"), QPushButton("I'm done")
        self.yes.setProperty("accent", True)
        for b in (self.yes, self.no):
            b.setFocusPolicy(Qt.NoFocus)
            b.setMinimumWidth(130)
            row.addWidget(b)
        access.make_keyboard(self)
        lay.addLayout(row)
        self.yes.clicked.connect(lambda: self._answer(True))
        self.no.clicked.connect(lambda: self._answer(False))
        viewer.installEventFilter(self)
        self.hide()

    def ask(self, next_title: str):
        self.sub.setText(f"Next: {next_title}" if next_title else "")
        self.adjustSize()
        self._place()
        self.show()
        self.raise_()
        self.yes.setFocus(Qt.TabFocusReason)  # nothing plays: Return answers it
        access.announce(self, "Are you still watching? Keep watching, or I'm done.", now=True)

    def _answer(self, yes: bool):
        self.parentWidget().setFocus()
        self.hide()
        self.answered.emit(yes)

    def _place(self):
        v = self.parentWidget()
        self.move((v.width() - self.width()) // 2, (v.height() - self.height()) // 2)

    def eventFilter(self, obj, e):
        if e.type() == QEvent.Resize and self.isVisible():
            self._place()
        return False

    def mousePressEvent(self, e):
        e.accept()

    def mouseReleaseEvent(self, e):
        e.accept()


# ------------------------------------------------------------------------------------------- logic
class SleepTimer(QObject):
    """Stops after a time, or at the end of the video. The last seconds fade out."""

    changed = Signal()
    fading = Signal(float)   # 1 … 0
    warned = Signal(int)     # seconds left
    done = Signal()

    FADE = 20.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.mode = 0          # minutes; -1: end of the video
        self._until = 0.0
        self._warned = False
        self._timer = QTimer(self, interval=250, timeout=self._tick)

    def set(self, minutes: int):
        was_fading = 0 < self.left < self.FADE
        self.mode = minutes
        self._warned = False
        if minutes > 0:
            self._until = time.monotonic() + minutes * 60
            self._timer.start()
        else:
            self._timer.stop()
        if was_fading:
            self.fading.emit(1.0)
        self.changed.emit()

    def add(self, minutes: int):
        if self.mode > 0:
            self._until += minutes * 60
            self._warned = False
            self.fading.emit(1.0)
            self.changed.emit()

    @property
    def left(self) -> float:
        return max(0.0, self._until - time.monotonic()) if self.mode > 0 else 0.0

    def _tick(self):
        left = self.left
        if left <= 60 and not self._warned:
            self._warned = True
            self.warned.emit(60)
        if left < self.FADE:
            self.fading.emit(left / self.FADE)
        if left <= 0:
            self._timer.stop()
            self.mode = 0
            self.done.emit()
            self.changed.emit()

    def video_ended(self) -> bool:
        """True if playback should end here."""
        if self.mode != -1:
            return False
        self.mode = 0
        self.done.emit()
        self.changed.emit()
        return True


class StillWatching:
    def __init__(self):
        self.reset()

    def reset(self):
        self.count = 0
        self.since = time.monotonic()

    def ask_before_next(self) -> bool:
        """Called when the next video is about to start by itself."""
        self.count += 1
        return self.count >= STILL_VIDEOS and time.monotonic() - self.since >= STILL_MINUTES * 60


class Skipper(QObject):
    """Offers or does the skipping, by the position in the film."""

    offer = Signal(str)          # text of the button; "" hides it
    skipTo = Signal(float, str)  # position, what was skipped

    def __init__(self, parent=None):
        super().__init__(parent)
        self.segments: list[Segment] = []
        self._done: set[int] = set()
        self._shown = -1
        self._last = 0.0

    def set(self, segments: list[Segment]):
        segments = sorted(segments, key=lambda s: s.start)
        if segments == self.segments:
            return  # what was skipped stays skipped
        self.segments = segments
        self._done.clear()
        self._hide()

    def _hide(self):
        if self._shown >= 0:
            self._shown = -1
            self.offer.emit("")

    def at(self, t: float, duration: float, modes: dict[str, str]):
        """Called while playing. modes: {"intro": "off" / "button" / "auto", "credits": …}"""
        jumped = abs(t - self._last) > 3
        self._last = t
        now = next((i for i, s in enumerate(self.segments) if s.start <= t < s.end - 1.0 and modes.get(s.kind, "off") != "off"), -1)
        if now < 0:
            self._hide()
            return
        s = self.segments[now]
        if modes[s.kind] == "auto" and now not in self._done and not jumped:
            self._done.add(now)
            self.skipTo.emit(min(s.end, duration - 0.2), s.kind)
            return
        if jumped:
            self._done.add(now)  # somebody went there on purpose
        if self._shown != now:
            self._shown = now
            self.offer.emit("Skip intro" if s.kind == "intro" else "Skip credits")

    def skip_now(self, duration: float) -> None:
        if self._shown >= 0:
            s = self.segments[self._shown]
            self._done.add(self._shown)
            self._hide()
            self.skipTo.emit(min(s.end, duration - 0.2), s.kind)


class QueueStore:
    """The queue between sessions."""

    def __init__(self):
        self.file = paths.data_dir() / "queue.json"

    def load(self) -> list[str]:
        try:
            return [str(p) for p in json.loads(self.file.read_text(encoding="utf-8"))]
        except (OSError, ValueError, TypeError):
            return []

    def save(self, items: list[str]):
        try:
            if items:
                tmp = self.file.with_suffix(".tmp")
                tmp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8", errors="surrogatepass")
                os.replace(tmp, self.file)
            else:
                self.file.unlink(missing_ok=True)
        except OSError:
            pass
