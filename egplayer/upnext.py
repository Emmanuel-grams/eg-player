"""The "Up next" card shown over the last frame when a video ends."""
from __future__ import annotations

import os

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QFontMetrics, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from . import access

SECONDS = {"normal": 8, "long": 25, "wait": 0}  # "wait": until Play now is pressed


class UpNext(QFrame):
    play = Signal(str)
    turnedOff = Signal()

    def __init__(self, viewer):
        super().__init__(viewer)
        self.setObjectName("upNext")
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.ArrowCursor)
        self.path = ""
        self.patience = "normal"
        self.lift = 18  # distance from the bottom
        self._left = 0
        self._timer = QTimer(self, interval=1000, timeout=self._tick)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 12, 14, 12)
        lay.setSpacing(12)
        self.picture = QLabel()
        self.picture.setFixedSize(144, 81)
        self.picture.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.picture)
        col = QVBoxLayout()
        col.setSpacing(4)
        self.head = QLabel()
        self.head.setProperty("dim", True)
        self.name = QLabel()
        self.name.setObjectName("upNextName")
        self.name.setFixedWidth(250)
        row = QHBoxLayout()
        self.btn_play, self.btn_cancel, self.btn_off = QPushButton("Play now"), QPushButton("Cancel"), QPushButton("Turn off")
        self.btn_play.setProperty("accent", True)
        self.btn_off.setObjectName("linkButton")
        self.btn_off.setToolTip("Stop playing the next video by itself (Playback menu)")
        for b in (self.btn_play, self.btn_cancel, self.btn_off):
            b.setFocusPolicy(Qt.NoFocus)
            row.addWidget(b)
        access.make_keyboard(self)
        row.addStretch(1)
        col.addWidget(self.head)
        col.addWidget(self.name)
        col.addLayout(row)
        lay.addLayout(col)
        self.btn_play.clicked.connect(self._play)
        self.btn_cancel.clicked.connect(self.cancel)
        self.btn_off.clicked.connect(self._turn_off)
        viewer.installEventFilter(self)
        self.hide()

    @property
    def active(self) -> bool:
        return not self.isHidden()

    def offer(self, path: str, picture: str = ""):
        self.path = path
        self._left = SECONDS[self.patience]
        pm = QPixmap(picture) if picture else QPixmap()
        self.picture.setVisible(not pm.isNull())
        if not pm.isNull():
            self.picture.setPixmap(pm.scaled(self.picture.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        name = os.path.splitext(os.path.basename(path))[0]
        self.name.setText(QFontMetrics(self.name.font()).elidedText(name, Qt.ElideMiddle, 246))
        self.name.setToolTip(path)
        self._show_count()
        self.adjustSize()
        self._place()
        self.show()
        self.raise_()
        if self._left:
            self._timer.start()
        access.announce(self, f"Up next{f' in {self._left} seconds' if self._left else ''}: {name}")

    def cancel(self):
        self._timer.stop()
        self.hide()

    def _show_count(self):
        self.head.setText(f"Up next in {self._left} s" if self._left else "Up next")

    def _tick(self):
        self._left -= 1
        if self._left <= 0:
            self._play()
        else:
            self._show_count()

    def _play(self):
        self.cancel()
        self.play.emit(self.path)

    def _turn_off(self):
        self.cancel()
        self.turnedOff.emit()

    def _place(self):
        v = self.parentWidget()
        self.move(max(0, v.width() - self.width() - 18), max(0, v.height() - self.height() - self.lift))

    def eventFilter(self, obj, e):
        if e.type() == QEvent.Resize and self.isVisible():
            self._place()
        return False

    # clicks on the card must not reach the video underneath
    def mousePressEvent(self, e):
        e.accept()

    def mouseReleaseEvent(self, e):
        e.accept()

    def mouseDoubleClickEvent(self, e):
        e.accept()
