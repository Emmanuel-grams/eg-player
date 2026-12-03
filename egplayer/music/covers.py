"""Covers: small ones for the grids, large ones for now playing, their colour, and something to look at where there's none."""
from __future__ import annotations

import colorsys
import hashlib
import os
import threading
from collections import OrderedDict, deque

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QImageReader, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

SMALL = 360
LARGE = 1200


def color_of(img: QImage) -> str:
    """The colour a cover is remembered by: the most lively one there's enough of."""
    s = img.scaled(24, 24, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).convertToFormat(QImage.Format_RGB32)
    bins: dict[int, list] = {}
    for y in range(24):
        for x in range(24):
            c = s.pixelColor(x, y)
            h, l, sat = colorsys.rgb_to_hls(c.redF(), c.greenF(), c.blueF())
            b = bins.setdefault(int(h * 12) % 12 if sat > .12 else 12, [0.0, 0.0, 0.0, 0.0])
            w = .15 + sat * (1 - abs(2 * l - 1))
            for i, v in enumerate((c.redF() * w, c.greenF() * w, c.blueF() * w, w)):
                b[i] += v
    r, g, b, w = max(bins.values(), key=lambda v: v[3])
    return QColor.fromRgbF(min(1, r / w), min(1, g / w), min(1, b / w)).name()


def drawn(title: str, artist: str, size: int) -> QPixmap:
    """For an album without a cover: rings and strings out of its name, always the same for the same one."""
    h = hashlib.md5(f"{title}|{artist}".encode("utf-8", "replace")).digest()
    hue = h[0] / 255
    c = lambda s, v, dh=0.0: QColor.fromHsvF((hue + dh) % 1, s, v)
    pm = QPixmap(size, size)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    g = QLinearGradient(0, 0, size, size)
    g.setColorAt(0, c(.55, .30))
    g.setColorAt(1, c(.60, .14, .08))
    p.fillRect(pm.rect(), g)
    cx, cy = size * (.25 + h[1] / 510), size * (.25 + h[2] / 510)
    for i in range(6):
        p.setPen(QPen(QColor.fromHsvF((hue + i * .02) % 1, .45, .55 + i * .05, .55), max(1.0, size / 160)))
        r = size * (.10 + i * .09 + h[3 + i] / 6000)
        p.drawEllipse(QPointF(cx, cy), r, r)
    for i in range(5):
        x = size * (.2 + i * .15)
        path = QPainterPath(QPointF(x, 0))
        path.cubicTo(QPointF(x + (h[9] - 128) / 400 * size, size * .33), QPointF(x - (h[10] - 128) / 400 * size, size * .66), QPointF(x, size))
        p.setPen(QPen(QColor(255, 255, 255, 46), max(1.0, size / 220)))
        p.drawPath(path)
    letter = next((ch for ch in title if ch.isalnum()), "")
    if letter:
        f = p.font()
        f.setPixelSize(int(size * .30))
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(255, 255, 255, 190))
        p.drawText(QRectF(size * .08, size * .60, size * .84, size * .34), Qt.AlignLeft | Qt.AlignBottom, letter.upper())
    p.end()
    return pm


LIKED = "@liked"     # db.LIKED_COVER: the album of liked songs


def liked_cover(size: int) -> QPixmap:
    """The liked songs' cover: a heart on the accent, darker to the corner"""
    pm = QPixmap(size, size)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    g = QLinearGradient(0, 0, size, size)
    g.setColorAt(0, QColor("#ff9a5c"))
    g.setColorAt(.55, QColor("#e2551f"))
    g.setColorAt(1, QColor("#5a1f0c"))
    p.fillRect(pm.rect(), g)
    # a heart: two round lobes and a point, half the cover wide
    w = size * .50
    cx, top = size / 2, size * .31
    bottom = top + w * .80
    path = QPainterPath(QPointF(cx, bottom))
    path.cubicTo(QPointF(cx - w * .62, top + w * .40), QPointF(cx - w * .52, top - w * .16), QPointF(cx - w * .24, top - w * .02))
    path.cubicTo(QPointF(cx - w * .10, top + w * .04), QPointF(cx, top + w * .14), QPointF(cx, top + w * .17))
    path.cubicTo(QPointF(cx, top + w * .14), QPointF(cx + w * .10, top + w * .04), QPointF(cx + w * .24, top - w * .02))
    path.cubicTo(QPointF(cx + w * .52, top - w * .16), QPointF(cx + w * .62, top + w * .40), QPointF(cx, bottom))
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 255, 255, 240))
    p.drawPath(path)
    p.end()
    return pm


class Covers(QObject):
    ready = Signal(str)                  # the name of a cover that can be had now
    colorFound = Signal(str, str)        # name, colour
    _made = Signal(str, int, object, str)

    def __init__(self, folder: str, parent=None, workers: int = 2):
        super().__init__(parent)
        self.folder = folder
        self._have: OrderedDict[tuple[str, int], QPixmap] = OrderedDict()
        self._want: deque[tuple[str, int]] = deque()
        self._asked: set[tuple[str, int]] = set()
        self._none: set[str] = set()
        self._cond = threading.Condition()
        self._stop = False
        self._made.connect(self._on_made)
        self._threads = [threading.Thread(target=self._work, daemon=True) for _ in range(workers)]
        for t in self._threads:
            t.start()

    def shutdown(self):
        with self._cond:
            self._stop = True
            self._want.clear()
            self._cond.notify_all()

    def get(self, name: str, size: int = SMALL) -> QPixmap | None:
        """The cover, or None for now: `ready` tells when."""
        if name == LIKED:
            key = (name, size)
            if key not in self._have:
                self._have[key] = liked_cover(size)
            return self._have[key]
        if not name or name == "-" or name in self._none:
            return None
        key = (name, size)
        pm = self._have.get(key)
        if pm is not None:
            self._have.move_to_end(key)
            return pm
        if key not in self._asked:
            self._asked.add(key)
            with self._cond:
                self._want.appendleft(key)
                while len(self._want) > 400:  # scrolled past long ago
                    self._asked.discard(self._want.pop())
                self._cond.notify()
        return None

    def _work(self):
        while True:
            with self._cond:
                while not self._want and not self._stop:
                    self._cond.wait()
                if self._stop:
                    return
                name, size = self._want.popleft()
            img, color = self._load(name, size)
            try:
                self._made.emit(name, size, img, color)
            except RuntimeError:
                return

    def _load(self, name, size):
        small = os.path.join(self.folder, "small", name + ".jpg")
        if size <= SMALL and os.path.exists(small):
            img = QImage(small)
            if not img.isNull():
                return img, ""
        img = self._read(os.path.join(self.folder, name), size)
        if img is None:
            return None, ""
        color = color_of(img)
        if size <= SMALL:
            try:
                os.makedirs(os.path.dirname(small), exist_ok=True)
                img.save(small, "JPG", 88)
            except OSError:
                pass
        return img, color

    @staticmethod
    def _read(path: str, size: int) -> QImage | None:
        r = QImageReader(path)
        r.setDecideFormatFromContent(True)
        r.setAutoTransform(True)
        r.setAllocationLimit(256)
        s = r.size()
        if s.isValid():
            if s.width() * s.height() > 120_000_000:
                return None
            k = size / max(1, min(s.width(), s.height()))
            if k < 1:
                r.setScaledSize(QSize(max(1, round(s.width() * k)), max(1, round(s.height() * k))))
        img = r.read()
        if img.isNull():
            return None
        w, h = img.width(), img.height()
        m = min(w, h)
        if w != h:  # the middle of it
            img = img.copy((w - m) // 2, (h - m) // 2, m, m)
        if m > size:
            img = img.scaled(size, size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        return img.convertToFormat(QImage.Format_RGB32)

    def _on_made(self, name, size, img, color):
        self._asked.discard((name, size))
        if img is None:
            self._none.add(name)
        else:
            self._have[(name, size)] = QPixmap.fromImage(img)
            small = sum(1 for k in self._have if k[1] <= SMALL)
            while small > 700 or len(self._have) - small > 6:
                for k in self._have:
                    if (k[1] <= SMALL) == (small > 700):
                        del self._have[k]
                        small -= k[1] <= SMALL
                        break
            if color:
                self.colorFound.emit(name, color)
        self.ready.emit(name)
