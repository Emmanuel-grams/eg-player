"""Media browser: every video on the PC (or in the chosen folders) as a searchable grid of thumbnails."""
from __future__ import annotations

import os
import re
import subprocess
import time
from collections import OrderedDict

from PySide6.QtCore import (QAbstractListModel, QEvent, QModelIndex, QPointF, QRect, QRectF, QSize, Qt, QTimer,
                            Signal)
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QGuiApplication, QKeySequence, QPainter, QPainterPath, QPen,
                           QPixmap, QPolygonF, QShortcut)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
                               QLineEdit, QListView, QListWidget, QMenu, QMessageBox, QPushButton, QSlider, QSplitter,
                               QStackedWidget, QStyle, QStyledItemDelegate, QTreeWidgetItem, QVBoxLayout,
                               QWidget)

from . import access, appicon, media, motion, scanner, sources, theme
from .library import Details, Library, Previews, Video, is_under, norm
from .lists import Lists
from .movie import spoken_time
from .playqueue import PlayQueue
from .positions import Positions

SORTS = (("newest", "Newest first"), ("name", "Name"), ("largest", "Largest first"), ("longest", "Longest first"),
         ("oldest", "Oldest first"))
TEXT_H = 48
PAD = 8
ROLE_VIDEO = Qt.UserRole
KEY_ALL, KEY_CONTINUE, KEY_QUEUE, KEY_RECENT = "*all", "*continue", "*queue", "*recent"
KEY_FAV, KEY_LATER = "*favourites", "*later"
IN_ORDER = (KEY_CONTINUE, KEY_QUEUE, KEY_RECENT, KEY_FAV, KEY_LATER)  # lists with an order of their own


def natural_key(s: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s.lower())]


def size_text(n: int) -> str:
    v = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if v < 1000 or unit == "GB":
            return f"{v:.0f} {unit}" if v >= 100 or unit in ("B", "KB") else f"{v:.1f} {unit}"
        v /= 1024
    return ""


def length_text(sec: float) -> str:
    s = max(1, int(round(sec)))
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def quality_text(w: int, h: int) -> str:
    """The usual name for a picture size, judged by the long side so cropped and vertical videos fit too."""
    long, short = max(w, h), min(w, h)
    for limit, name in ((7600, "8K"), (5000, "5K"), (3800, "4K"), (2500, "1440p"), (1900, "1080p"), (1270, "720p")):
        if long >= limit:
            return name
    return f"{short}p" if short else ""


# ------------------------------------------------------------------------------------------- grid
class VideoModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[Video] = []
        self.index_of: dict[str, int] = {}
        self.failed: set[str] = set()
        self.positions: Positions | None = None
        self.lists: Lists | None = None
        self._thumbs: OrderedDict[str, QPixmap] = OrderedDict()

    def set_rows(self, rows: list[Video]):
        self.beginResetModel()
        self.rows = rows
        self.index_of = {norm(v.path): i for i, v in enumerate(rows)}
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, idx, role=Qt.DisplayRole):
        if not idx.isValid() or idx.row() >= len(self.rows):
            return None
        v = self.rows[idx.row()]
        if role == Qt.DisplayRole:
            return v.name
        if role == ROLE_VIDEO:
            return v
        if role == Qt.AccessibleTextRole:
            where = self.positions.get(v.path) if self.positions is not None else None
            seen = "" if where is None else ", watched" if where.done else ", partly watched"
            fav = ", favourite" if self.lists is not None and self.lists.has("favourites", v.path) else ""
            return f"{v.name}{', ' + spoken_time(v.duration) if v.duration > 0 else ''}{seen}{fav}"
        if role == Qt.ToolTipRole:
            bits = [size_text(v.size)] if v.size else []
            if v.width:
                bits.insert(0, f"{v.width}×{v.height}")
            if v.duration > 0:
                bits.insert(0, length_text(v.duration))
            extra = "\nOnline only - opening it downloads it" if v.cloud else ""
            return f"{v.name}\n{'  ·  '.join(bits)}\n{v.folder}{extra}"
        return None

    def thumb(self, key: str) -> QPixmap | None:
        pm = self._thumbs.get(key)
        if pm is not None:
            self._thumbs.move_to_end(key)
        return pm

    def set_thumb(self, key: str, pm: QPixmap):
        self._thumbs[key] = pm
        while len(self._thumbs) > 240:
            self._thumbs.popitem(last=False)

    def touch(self, key: str):
        i = self.index_of.get(key)
        if i is not None:
            idx = self.index(i)
            self.dataChanged.emit(idx, idx)


class VideoDelegate(QStyledItemDelegate):
    """Draws a card: thumbnail with its length, name, and a line of details."""

    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self._name_font = theme.ui_font()
        self._name_font.setPixelSize(13)
        self._dim_font = theme.ui_font()
        self._dim_font.setPixelSize(12)
        self._badge_font = theme.ui_font()
        self._badge_font.setPixelSize(11)
        self._badge_font.setWeight(QFont.DemiBold)
        self._glyph_font = theme.icon_font(26)
        self._tick_font = theme.icon_font(10)
        self._queue_font = theme.icon_font(13)

    @staticmethod
    def picture_rect(cell: QRect) -> QRect:
        r = cell.adjusted(PAD, PAD, -PAD, -PAD)
        return QRect(r.left(), r.top(), r.width(), r.width() * 9 // 16)

    @classmethod
    def play_rect(cls, cell: QRect) -> QRectF:
        c = QRectF(cls.picture_rect(cell)).center()
        return QRectF(c.x() - 22, c.y() - 22, 44, 44)

    @classmethod
    def queue_rect(cls, cell: QRect) -> QRectF:
        r = cls.picture_rect(cell)
        return QRectF(r.right() - 33, r.top() + 6, 28, 28)

    @classmethod
    def star_rect(cls, cell: QRect) -> QRectF:
        r = cls.picture_rect(cell)
        return QRectF(r.left() + 6, r.top() + 6, 28, 28)

    def sizeHint(self, opt, idx):
        return self.view.gridSize()

    def paint(self, p: QPainter, opt, idx):
        v: Video = idx.data(ROLE_VIDEO)
        if v is None:
            return
        key = norm(v.path)
        cell = opt.rect
        pic = self.picture_rect(cell)
        hover = bool(opt.state & QStyle.State_MouseOver)
        selected = bool(opt.state & QStyle.State_Selected)
        p.save()
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        if hover or selected:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.pick("#2d241f", theme.SOFT) if selected else theme.HOVER))
            p.drawRoundedRect(QRectF(cell).adjusted(2, 2, -2, -2), 9, 9)

        # picture
        path = QPainterPath()
        path.addRoundedRect(QRectF(pic), 6, 6)
        p.fillPath(path, QColor(theme.pick("#0c0c0e", "#e2e2e7")))
        preview = self.view.preview_picture(key)
        pm = preview or self.view.videos.thumb(key)
        if pm is not None:
            p.save()
            p.setClipPath(path)
            s = min(pic.width() / pm.width(), pic.height() / pm.height())
            if pm.width() / pm.height() > 1.2:  # near 16:9: fill the card, trimming a little
                s = max(pic.width() / pm.width(), pic.height() / pm.height())
            w, h = pm.width() * s, pm.height() * s
            p.drawPixmap(QRectF(pic.center().x() + .5 - w / 2, pic.center().y() + .5 - h / 2, w, h), pm, QRectF(pm.rect()))
            p.restore()
        else:
            p.setPen(QColor(theme.pick("#4c4c54", "#a3a3ab")))
            p.setFont(self._glyph_font)
            cloud, bad = v.cloud, key in self.view.videos.failed
            cloud = cloud or not sources.is_file(v.path)
            p.drawText(pic, Qt.AlignCenter, theme.ICONS["cloud" if cloud else "broken" if bad else "video"]
                       if theme.icon_families() else "▶")
        if preview is not None:
            t = self.view.preview_times[self.view.preview_at]
            self._badge(p, pic, f"{length_text(t)} / {length_text(v.duration)}", lift=5)
            self._segments(p, pic)
        elif v.duration > 0:
            self._badge(p, pic, length_text(v.duration))
        where = self.view.positions.get(v.path)
        queued = v.path in self.view.queue
        if where is not None and preview is None:
            self._watched(p, pic, path, where, 34 if queued or hover else 0)
        fav = self.view.lists.has("favourites", v.path)
        if fav or hover:
            s = self.star_rect(cell)
            hot_s = hover and s.contains(QPointF(self.view.viewport().mapFromGlobal(self.view.cursor().pos())))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 225) if hot_s else QColor(0, 0, 0, 175))
            p.drawEllipse(s)
            p.setPen(QColor("#141414") if hot_s and not fav else QColor(theme.ACCENT if fav else "#ffffff"))
            p.setFont(self._queue_font)
            p.drawText(s, Qt.AlignCenter, theme.ICONS["star_on" if fav else "star"] if theme.icon_families() else "★" if fav else "☆")
        if self.view.lists.has("later", v.path):
            s = self.star_rect(cell).translated(34 if fav or hover else 0, 0)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 175))
            p.drawEllipse(s)
            p.setPen(QColor(theme.ACCENT))
            p.setFont(self._queue_font)
            p.drawText(s, Qt.AlignCenter, theme.ICONS["later"] if theme.icon_families() else "◷")
        if queued or hover:
            q = self.queue_rect(cell)
            hot_q = hover and q.contains(QPointF(self.view.viewport().mapFromGlobal(self.view.cursor().pos())))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.ACCENT) if queued else QColor(255, 255, 255, 225) if hot_q else QColor(0, 0, 0, 175))
            p.drawEllipse(q)
            p.setPen(QColor("#141414" if queued or hot_q else "#ffffff"))
            p.setFont(self._queue_font)
            p.drawText(q, Qt.AlignCenter, theme.ICONS["check" if queued else "add"] if theme.icon_families() else "+")
        if hover:
            r = self.play_rect(cell)
            hot = r.contains(QPointF(self.view.viewport().mapFromGlobal(self.view.cursor().pos())))
            faint = preview is not None and not hot  # the frames are what matters now
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.ACCENT) if hot else QColor(0, 0, 0, 60 if faint else 165))
            p.drawEllipse(r)
            c = r.center()
            p.setBrush(QColor(255, 255, 255, 120 if faint else 255))
            p.drawPolygon(QPolygonF([QPointF(c.x() - 5, c.y() - 9), QPointF(c.x() + 10, c.y()), QPointF(c.x() - 5, c.y() + 9)]))
        if selected:
            p.setPen(QPen(QColor(theme.ACCENT), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(cell).adjusted(2, 2, -2, -2), 9, 9)

        # text
        x, w, y = pic.left() + 2, pic.width() - 4, pic.bottom() + 7
        p.setFont(self._name_font)
        p.setPen(QColor(theme.TEXT))
        name = v.label
        p.drawText(QRect(x, y, w, 19), Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine,
                   QFontMetrics(self._name_font).elidedText(name, Qt.ElideRight, w))
        bits = [t for t in (quality_text(v.width, v.height), size_text(v.size) if v.size else "", sources.place(v.path)) if t]
        p.setFont(self._dim_font)
        p.setPen(QColor(theme.TEXT_DIM))
        p.drawText(QRect(x, y + 19, w, 18), Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine,
                   QFontMetrics(self._dim_font).elidedText("  ·  ".join(bits), Qt.ElideRight, w))
        p.restore()

    def _segments(self, p, pic):
        """One mark per preview frame along the bottom of the picture; the one showing is bright."""
        n = len(self.view.preview_times)
        w = (pic.width() - 12) / n
        p.setPen(Qt.NoPen)
        for i in range(n):
            loaded = i in self.view.preview
            p.setBrush(QColor(theme.ACCENT) if i == self.view.preview_at else QColor(255, 255, 255, 120 if loaded else 45))
            p.drawRoundedRect(QRectF(pic.left() + 6 + i * w + 1, pic.bottom() - 5, max(1.0, w - 2), 3), 1.5, 1.5)

    def _watched(self, p, pic, path, where, aside=0):
        """How far it was watched: a line along the bottom, or a tick once finished."""
        if where.done:
            r = QRectF(pic.right() - 23 - aside, pic.top() + 6, 18, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 170))
            p.drawEllipse(r)
            p.setPen(QColor(theme.ACCENT))
            p.setFont(self._tick_font)
            p.drawText(r, Qt.AlignCenter, theme.ICONS["check"] if theme.icon_families() else "✓")
            return
        p.save()
        p.setClipPath(path)
        p.fillRect(QRectF(pic.left(), pic.bottom() - 3, pic.width(), 4), QColor(0, 0, 0, 150))
        p.fillRect(QRectF(pic.left(), pic.bottom() - 3, pic.width() * where.fraction, 4), QColor(theme.ACCENT))
        p.restore()

    def _badge(self, p, pic, text, lift=3):
        p.setFont(self._badge_font)
        w = QFontMetrics(self._badge_font).horizontalAdvance(text) + 10
        r = QRectF(pic.right() - w - 5, pic.bottom() - 22 - lift, w, 17)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 190))
        p.drawRoundedRect(r, 4, 4)
        p.setPen(QColor("#f0f0f0"))
        p.drawText(r, Qt.AlignCenter, text)


class VideoGrid(QListView):
    playRequested = Signal(str)
    queueToggled = Signal(str)
    visibleChanged = Signal()
    previewWanted = Signal(object)   # the Video under the pointer
    previewEnded = Signal()

    def __init__(self, positions: Positions, queue: PlayQueue, lists: Lists, parent=None):
        super().__init__(parent)
        self.positions = positions
        self.queue = queue
        self.lists = lists
        self.preview_key = ""                  # the card under the pointer
        self.preview: dict[int, QPixmap] = {}  # its frames so far
        self.preview_times: list[float] = []
        self.preview_at = -1
        self._steered = 0.0
        self._hover_timer = QTimer(self, singleShot=True, interval=280, timeout=self._begin_preview)
        self._cycle = QTimer(self, interval=750, timeout=self._next_frame)
        self.videos = VideoModel(self)
        self.videos.positions = positions
        self.videos.lists = lists
        self.setModel(self.videos)
        self.target = 240
        self.setViewMode(QListView.IconMode)
        self.setMovement(QListView.Static)
        self.setResizeMode(QListView.Adjust)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)  # so the width, and with it the columns, stay put
        self.setMouseTracking(True)
        self.viewport().setAttribute(Qt.WA_Hover)
        self.setFrameShape(QListView.NoFrame)
        self.setItemDelegate(VideoDelegate(self))
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self._visible_timer = QTimer(self, singleShot=True, interval=60, timeout=self.visibleChanged.emit)
        self.verticalScrollBar().valueChanged.connect(lambda _: (self.end_preview(), self._visible_timer.start()))
        self.doubleClicked.connect(lambda i: self._play(i))
        self.verticalScrollBar().setSingleStep(40)

    def set_target(self, px: int):
        self.target = px
        self._fit()

    def _fit(self):
        """Columns that fill the width exactly."""
        w = self.viewport().width() - 2
        if w < 50:
            return
        cell = w // max(1, round(w / self.target))
        size = QSize(cell, (cell - 2 * PAD) * 9 // 16 + TEXT_H + 2 * PAD)
        if size != self.gridSize():
            self.setGridSize(size)
            self.verticalScrollBar().setSingleStep(size.height() // 4)
        self._visible_timer.start()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    # ---- preview: a hovered card runs through frames from all over its video
    def preview_picture(self, key: str) -> QPixmap | None:
        return self.preview.get(self.preview_at) if key == self.preview_key else None

    def end_preview(self):
        self._hover_timer.stop()
        self._cycle.stop()
        if not self.preview_key:
            return
        key, self.preview_key = self.preview_key, ""
        self.preview, self.preview_times, self.preview_at = {}, [], -1
        self.previewEnded.emit()
        self.videos.touch(key)

    def _hovered(self, pos):
        idx = self.indexAt(pos)
        v = idx.data(ROLE_VIDEO) if idx.isValid() else None
        key = norm(v.path) if v is not None else ""
        if key != self.preview_key:
            self.end_preview()
            self.preview_key = key
            if key and not v.cloud and key not in self.videos.failed and not access.calm():
                self._hover_timer.start()
        elif self.preview:
            pic = VideoDelegate.picture_rect(self.visualRect(idx))
            if pic.contains(pos):  # moving along the picture moves through the video
                n = len(self.preview_times)
                want = min(n - 1, (pos.x() - pic.left()) * n // max(1, pic.width()))
                self.preview_at = min(self.preview, key=lambda i: abs(i - want))
                self._steered = time.monotonic()

    def _begin_preview(self):
        i = self.videos.index_of.get(self.preview_key)
        if i is None:
            return
        v = self.videos.rows[i]
        if v.duration < 0:  # not read yet
            self._hover_timer.start()
            return
        self.preview_times = media.preview_times(v.duration)
        if len(self.preview_times) > 1 and v.width:
            self.previewWanted.emit(v)

    def add_frame(self, key: str, i: int, img):
        if key != self.preview_key or i >= len(self.preview_times) or media._is_black(img):
            return
        self.preview[i] = QPixmap.fromImage(img)
        if self.preview_at < 0 and len(self.preview) >= min(2, len(self.preview_times)):
            self.preview_at = min(self.preview)
            self._cycle.start()
        self.videos.touch(key)

    def _next_frame(self):
        if self.preview and time.monotonic() - self._steered > 1.4:
            have = sorted(self.preview)
            self.preview_at = next((i for i in have if i > self.preview_at), have[0])
            self.videos.touch(self.preview_key)

    def viewportEvent(self, e):
        if e.type() == QEvent.Leave:
            self.end_preview()
        elif e.type() == QEvent.ToolTip:  # not over the picture, where it would cover the preview
            idx = self.indexAt(e.pos())
            if idx.isValid() and VideoDelegate.picture_rect(self.visualRect(idx)).contains(e.pos()):
                return True
        return super().viewportEvent(e)

    def set_videos(self, rows: list[Video], keep_place: bool):
        self.end_preview()
        cur = self.currentIndex().data(ROLE_VIDEO) if self.currentIndex().isValid() else None
        pos = self.verticalScrollBar().value()
        self.videos.set_rows(rows)
        if keep_place:
            self.doItemsLayout()
            self.verticalScrollBar().setValue(pos)
        else:
            self.scrollToTop()
        if cur is not None:
            i = self.videos.index_of.get(norm(cur.path))
            if i is not None:
                sel = self.videos.index(i)
                self.selectionModel().setCurrentIndex(sel, self.selectionModel().SelectionFlag.ClearAndSelect)
                if keep_place:
                    self.verticalScrollBar().setValue(pos)
        self._visible_timer.start()

    def visible_videos(self) -> list[Video]:
        """What's on screen, then the next screenful."""
        rows = self.videos.rows
        g = self.gridSize()
        if not rows or g.height() < 10:
            return []
        cols = max(1, self.viewport().width() // g.width())
        top = self.verticalScrollBar().value()
        first = top // g.height() * cols
        shown = (self.viewport().height() // g.height() + 2) * cols
        return rows[first:first + shown * 2]

    def _play(self, idx):
        v = idx.data(ROLE_VIDEO)
        if v is not None:
            self.playRequested.emit(v.path)

    def _on_star_button(self, e) -> bool:
        idx = self.indexAt(e.position().toPoint())
        return (e.button() == Qt.LeftButton and idx.isValid()
                and VideoDelegate.star_rect(self.visualRect(idx)).contains(e.position()))

    def _on_queue_button(self, e) -> bool:
        idx = self.indexAt(e.position().toPoint())
        return (e.button() == Qt.LeftButton and idx.isValid()
                and VideoDelegate.queue_rect(self.visualRect(idx)).contains(e.position()))

    def mousePressEvent(self, e):
        if self._on_queue_button(e) or self._on_star_button(e):  # leaves the selection alone
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        idx = self.indexAt(e.position().toPoint())
        if self._on_queue_button(e):
            self.queueToggled.emit(idx.data(ROLE_VIDEO).path)
            self.update(idx)
            return
        if self._on_star_button(e):
            self.lists.toggle("favourites", idx.data(ROLE_VIDEO).path)
            return
        hit = (e.button() == Qt.LeftButton and idx.isValid() and not e.modifiers()
               and VideoDelegate.play_rect(self.visualRect(idx)).contains(e.position()))
        super().mouseReleaseEvent(e)
        if hit:
            self._play(idx)

    def mouseDoubleClickEvent(self, e):
        idx = self.indexAt(e.position().toPoint())
        if idx.isValid() and VideoDelegate.play_rect(self.visualRect(idx)).contains(e.position()):
            return  # the first click already plays it
        if self._on_queue_button(e) or self._on_star_button(e):
            return
        super().mouseDoubleClickEvent(e)

    def selected_videos(self) -> list[Video]:
        rows = sorted(i.row() for i in self.selectionModel().selectedIndexes())
        return [self.videos.rows[r] for r in rows if r < len(self.videos.rows)]

    def mouseMoveEvent(self, e):
        super().mouseMoveEvent(e)
        self._hovered(e.position().toPoint())
        idx = self.indexAt(e.position().toPoint())
        if idx.isValid():
            self.update(idx)  # the play button lights up under the pointer

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.currentIndex().isValid():
            self._play(self.currentIndex())
            return
        super().keyPressEvent(e)


# ------------------------------------------------------------------------------------------- locations
class LocationsDialog(QDialog):
    def __init__(self, folders: list[str], whole_pc: bool, programs: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Where to look for videos")
        self.setMinimumSize(520, 380)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        self.chk = QCheckBox("This whole PC (every internal and USB drive)")
        self.chk.setChecked(whole_pc)
        lay.addWidget(self.chk)
        note = QLabel("Skips Windows and hidden folders, and videos that belong to a program or game (cutscenes, tutorials).")
        note.setProperty("dim", True)
        note.setWordWrap(True)
        lay.addWidget(note)
        self.chk_programs = QCheckBox("Include videos inside programs and games")
        self.chk_programs.setChecked(programs)
        self.chk_programs.setEnabled(whole_pc)
        self.chk.toggled.connect(self.chk_programs.setEnabled)
        lay.addWidget(self.chk_programs)
        lay.addWidget(QLabel("Folders (with everything inside them):"))
        row = QHBoxLayout()
        self.list = QListWidget()
        self.list.addItems(folders)
        row.addWidget(self.list, 1)
        col = QVBoxLayout()
        add, self.rem = QPushButton("Add…"), QPushButton("Remove")
        for b in (add, self.rem):
            b.setAutoDefault(False)
            col.addWidget(b)
        col.addStretch(1)
        row.addLayout(col)
        lay.addLayout(row, 1)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        ok, cancel = QPushButton("Save"), QPushButton("Cancel")
        ok.setDefault(True)
        bottom.addWidget(cancel)
        bottom.addWidget(ok)
        lay.addLayout(bottom)
        add.clicked.connect(self._add)
        self.rem.clicked.connect(lambda: [self.list.takeItem(self.list.row(i)) for i in self.list.selectedItems()])
        ok.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)

    def _add(self):
        d = QFileDialog.getExistingDirectory(self, "Choose a folder with videos", os.path.expanduser("~"))
        if d:
            self.list.addItem(os.path.abspath(d))

    def folders(self) -> list[str]:
        return [self.list.item(i).text() for i in range(self.list.count())]


# ------------------------------------------------------------------------------------------- the page
class MediaBrowser(QWidget):
    openRequested = Signal(str)        # a video to play
    restartRequested = Signal(str)     # … from its beginning, wherever it was stopped
    movieRequested = Signal(str)       # … in movie mode
    queueRequested = Signal(list, bool)  # videos for the queue; True: right after the current one
    playQueueRequested = Signal(list)  # make these the queue and start ([]: start the queue as it is)
    movieToggled = Signal(bool)        # open videos in movie mode
    editRequested = Signal(str)        # a video for the editor's media pool
    openFileRequested = Signal()       # the file dialog

    def __init__(self, qs, positions: Positions, queue: PlayQueue, lists: Lists, parent=None):
        super().__init__(parent)
        self.qs = qs
        self.positions = positions
        self.queue = queue
        self.lists = lists
        self.library = Library(qs, self)
        self.details = Details(self)
        self.previews = Previews(self)
        self._key = KEY_ALL
        self._active = False
        self._stale = True

        # ---- left: what to show
        side = QWidget()
        side.setObjectName("browserSide")
        sl = QVBoxLayout(side)
        sl.setContentsMargins(8, 10, 8, 10)
        sl.setSpacing(8)
        self.tree = theme.RowTree()
        self.tree.setObjectName("browserTree")
        self.tree.setHeaderHidden(True)
        self.tree.setColumnCount(2)
        self.tree.setIndentation(14)
        self.tree.setUniformRowHeights(True)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, self.tree.header().ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, self.tree.header().ResizeMode.ResizeToContents)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        sl.addWidget(self.tree, 1)
        self.btn_add = QPushButton("Add folder…")
        self.btn_pc = QPushButton("Scan this PC")
        self.btn_where = QPushButton("Locations…")
        for b in (self.btn_add, self.btn_pc, self.btn_where):
            b.setFocusPolicy(Qt.NoFocus)
            sl.addWidget(b)

        # ---- right: the videos
        main = QWidget()
        ml = QVBoxLayout(main)
        ml.setContentsMargins(12, 10, 4, 0)
        ml.setSpacing(8)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.lbl_title = QLabel()
        self.lbl_title.setObjectName("browserTitle")
        self.lbl_count = QLabel()
        self.lbl_count.setProperty("dim", True)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search  (Ctrl+F)")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(130)
        self.search.setMaximumWidth(250)
        self.sort = QComboBox()
        for k, label in SORTS:
            self.sort.addItem(label, k)
        self.zoom = QSlider(Qt.Horizontal)
        self.zoom.setRange(150, 420)
        self.zoom.setFixedWidth(100)
        self.zoom.setToolTip("Thumbnail size (Ctrl + mouse wheel)")
        self.zoom.setFocusPolicy(Qt.NoFocus)
        self.zoom.setAccessibleName("Thumbnail size")
        self.zoom.setSingleStep(10)
        self.sort.setAccessibleName("Order")
        self.search.setAccessibleName("Search the videos")
        self.tree.setAccessibleName("Folders")
        self.btn_open = QPushButton("Open file…")
        self.btn_open.setFocusPolicy(Qt.NoFocus)
        self.btn_queue = QPushButton()
        self.btn_queue.setProperty("accent", True)
        self.btn_queue.setFocusPolicy(Qt.NoFocus)
        self.btn_queue.hide()
        self.btn_movie = QPushButton("Movie mode")
        self.btn_movie.setObjectName("movieToggle")
        self.btn_movie.setCheckable(True)
        self.btn_movie.setFocusPolicy(Qt.NoFocus)
        self.btn_movie.setToolTip("Open videos in movie mode: full screen, with nothing but the film")
        bar.addWidget(self.lbl_title)
        bar.addWidget(self.lbl_count)
        bar.addStretch(1)
        for w in (self.btn_queue, self.search, self.sort, self.zoom, self.btn_movie, self.btn_open):
            bar.addWidget(w)
        bar.addSpacing(8)
        ml.addLayout(bar)
        self.grid = VideoGrid(positions, queue, lists)
        self.grid.setObjectName("browserGrid")
        self.grid.setAccessibleName("Videos")
        self.empty = QLabel()
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setProperty("dim", True)
        self.body = motion.pages(QStackedWidget(), 0)
        self.body.addWidget(self.grid)
        self.body.addWidget(self.empty)
        ml.addWidget(self.body, 1)
        self.scanbar = QWidget()
        sb = QHBoxLayout(self.scanbar)
        sb.setContentsMargins(2, 2, 10, 8)
        self.lbl_scan = QLabel()
        self.lbl_scan.setProperty("dim", True)
        self.lbl_scan.setMinimumWidth(10)
        self.btn_stop = QPushButton("Stop")
        self.btn_stop.setFocusPolicy(Qt.NoFocus)
        sb.addWidget(self.lbl_scan, 1)
        sb.addWidget(self.btn_stop)
        self.scanbar.hide()
        ml.addWidget(self.scanbar)

        split = QSplitter(Qt.Horizontal)
        split.addWidget(side)
        split.addWidget(main)
        split.setStretchFactor(1, 1)
        split.setSizes([230, 1200])
        split.setCollapsible(0, False)
        split.setCollapsible(1, False)
        side.setMinimumWidth(170)

        self.pages = motion.pages(QStackedWidget(), 10)
        self.pages.addWidget(split)
        self.pages.addWidget(self._welcome())
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.pages)

        # ---- behaviour
        self._filter_timer = QTimer(self, singleShot=True, interval=120, timeout=lambda: self._fill(False))
        self._resort = QTimer(self, singleShot=True, interval=1200, timeout=lambda: self._fill(True))
        self.search.textChanged.connect(lambda _: self._filter_timer.start())
        self.search.installEventFilter(self)
        self.grid.viewport().installEventFilter(self)
        i = self.sort.findData(qs.value("browser/sort", "newest"))
        self.sort.setCurrentIndex(max(0, i))
        self.sort.currentIndexChanged.connect(self._on_sort)
        self.zoom.setValue(int(qs.value("browser/size", 240, type=int)))
        self.grid.target = self.zoom.value()
        self.zoom.valueChanged.connect(self._on_zoom)
        self.grid.playRequested.connect(self._play)
        self.grid.visibleChanged.connect(self._request_details)
        self.grid.customContextMenuRequested.connect(self._grid_menu)
        self.tree.currentItemChanged.connect(self._on_tree)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        self.btn_add.clicked.connect(self.add_folder)
        self.btn_pc.clicked.connect(self.scan_pc)
        self.btn_where.clicked.connect(self.edit_locations)
        self.btn_open.clicked.connect(self.openFileRequested)
        self.btn_stop.clicked.connect(self.library.stop)
        self.grid.queueToggled.connect(self._toggle_queued)
        self.btn_queue.clicked.connect(lambda: self.playQueueRequested.emit([]))
        self.btn_movie.toggled.connect(self.movieToggled)
        queue.changed.connect(self._on_queue)
        lists.changed.connect(self._on_lists)
        self.grid.previewWanted.connect(self.previews.want)
        self.grid.previewEnded.connect(self.previews.cancel)
        self.previews.frame.connect(self.grid.add_frame)
        self.details.ready.connect(self._on_details)
        self.library.changed.connect(self._on_library)
        self.library.progress.connect(self._on_progress)
        self.library.scanningChanged.connect(self._on_scanning)
        self.library.scanEnded.connect(self._on_scan_ended)
        for seq, slot in (("Ctrl+F", self._focus_search), ("F5", self.rescan)):
            sc = QShortcut(QKeySequence(seq), self, slot)
            sc.setContext(Qt.WidgetWithChildrenShortcut)
        self._show_page()

    def _welcome(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addStretch(2)
        icon = QLabel()
        icon.setPixmap(appicon.load(False).pixmap(88, 88))
        icon.setAlignment(Qt.AlignCenter)
        lay.addWidget(icon)
        t = QLabel("Find your videos")
        t.setObjectName("welcomeTitle")
        t.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)
        s = QLabel("Lyrelight can look through this PC, or only the folders you choose.")
        s.setProperty("dim", True)
        s.setAlignment(Qt.AlignCenter)
        lay.addWidget(s)
        lay.addSpacing(14)
        row = QHBoxLayout()
        row.addStretch(1)
        pc, folder = QPushButton("Scan this PC"), QPushButton("Choose a folder…")
        pc.setProperty("accent", True)
        for b in (pc, folder):
            b.setObjectName("welcomeButton")
            b.setFocusPolicy(Qt.NoFocus)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        note = QLabel("Scanning skips Windows, programs and games. It only reads; nothing is changed, moved or uploaded.")
        note.setProperty("dim", True)
        note.setAlignment(Qt.AlignCenter)
        lay.addSpacing(6)
        lay.addWidget(note)
        lay.addSpacing(10)
        one = QPushButton("Or open a single video…")
        one.setObjectName("linkButton")
        one.setCursor(Qt.PointingHandCursor)
        one.setFocusPolicy(Qt.NoFocus)
        r2 = QHBoxLayout()
        r2.addStretch(1)
        r2.addWidget(one)
        r2.addStretch(1)
        lay.addLayout(r2)
        lay.addStretch(3)
        pc.clicked.connect(self.scan_pc)
        folder.clicked.connect(self.add_folder)
        one.clicked.connect(self.openFileRequested)
        return w

    # ---------------------------------------------------------------- called by the main window
    def set_active(self, on: bool):
        self._active = on
        if on:
            if self._stale:
                self._refresh()
            elif self._key in IN_ORDER:
                self._fill(True)
            self._count_unfinished()
            self.take_keyboard()
            self._request_details()
        else:
            self.grid.end_preview()
            self.details.want([])

    def take_keyboard(self):
        """To the videos, or (none there yet) to nothing in particular, so no button lights up by itself."""
        (self.grid if self.grid.isVisible() else self).setFocus()

    def listed(self) -> list[str]:
        """The videos on show, in their order."""
        return [v.path for v in self.grid.videos.rows]

    def shutdown(self):
        self.grid.end_preview()
        self.previews.shutdown()
        self.details.shutdown()
        self.library.shutdown()

    # ---------------------------------------------------------------- where to look
    def add_folder(self):
        start = os.path.join(os.path.expanduser("~"), "Videos")
        d = QFileDialog.getExistingDirectory(self, "Choose a folder with videos", start)
        if d:
            self.add_folders([d])

    def add_folders(self, folders: list[str]):
        self.library.add_folders(folders)

    def scan_pc(self):
        if self.library.whole_pc:
            self.rescan()
        else:
            self.library.set_sources(self.library.folders, True)

    def rescan(self):
        if self.library.configured:
            self.library.scan(full=True)

    def edit_locations(self):
        lib = self.library
        dlg = LocationsDialog(lib.folders, lib.whole_pc, lib.programs, self)
        if dlg.exec() == QDialog.Accepted:
            before = ([norm(f) for f in lib.folders], lib.whole_pc, lib.programs)
            after = ([norm(f) for f in dlg.folders()], dlg.chk.isChecked(), dlg.chk_programs.isChecked())
            if before != after:
                lib.set_sources(dlg.folders(), dlg.chk.isChecked(), programs=dlg.chk_programs.isChecked())

    # ---------------------------------------------------------------- library → UI
    def _on_library(self):
        if self._active or not self.isVisible():
            self._refresh()
        else:
            self._stale = True

    def _refresh(self):
        self._stale = False
        self._show_page()
        self._fill_tree()
        self._fill(True)

    def _show_page(self):
        self.pages.setCurrentIndex(0 if self.library.configured else 1)
        self.btn_pc.setText("Rescan this PC" if self.library.whole_pc else "Scan this PC")

    def _on_progress(self, folder: str, n: int):
        if not self.scanbar.isVisibleTo(self):
            return
        text = f"Looking for videos…   {n:,} found   ·   {folder}"
        self.lbl_scan.setText(QFontMetrics(self.lbl_scan.font()).elidedText(text, Qt.ElideMiddle,
                                                                            max(120, self.lbl_scan.width() - 4)))

    def _on_scanning(self, on: bool):
        self.scanbar.setVisible(on)
        self.lbl_scan.setText("Looking for videos…" if on else "")
        self._update_empty()

    def _on_scan_ended(self, new: int, removed: int):
        win = self.window()
        if (new or removed) and hasattr(win, "statusBar"):
            bits = [f"{new:,} new" if new else "", f"{removed:,} no longer there" if removed else ""]
            win.statusBar().showMessage("Videos: " + ", ".join(b for b in bits if b), 6000)

    def _forget_recent(self, path: str):
        rec = self.qs.value("recent", []) or []
        self.qs.setValue("recent", [p for p in ([rec] if isinstance(rec, str) else rec) if p != path])
        bar = getattr(self.window(), "taskbar", None)
        if bar is not None:
            bar.recent_changed()
        self._fill(True)

    def _recent(self) -> list[Video]:
        rec = self.qs.value("recent", []) or []
        return self._from_paths([rec] if isinstance(rec, str) else rec)

    def _from_paths(self, files: list[str]) -> list[Video]:
        out = []
        for path in files:
            v = self.library.videos.get(norm(path))
            if v is None and (not sources.is_file(path) or sources.on_network(path)):
                v = Video(path, 0, 0, 0, duration=0.0)  # nothing to ask, or too slow to
            if v is None:
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                v = Video(path, st.st_size, int(st.st_mtime), int(st.st_ctime))
            out.append(v)
        return out

    def _rows(self) -> list[Video]:
        if self._key == KEY_RECENT:
            rows = self._recent()
        elif self._key == KEY_CONTINUE:
            rows = self._from_paths(self.positions.unfinished()[:200])
        elif self._key == KEY_QUEUE:
            rows = self._from_paths(self.queue.items)
        elif self._key in (KEY_FAV, KEY_LATER):
            rows = self._from_paths(self.lists.paths("favourites" if self._key == KEY_FAV else "later"))
        else:
            rows = self.library.available()
            if self._key != KEY_ALL:
                rows = [v for v in rows if is_under(norm(v.path), self._key)]
        words = self.search.text().lower().split()
        if words:
            rows = [v for v in rows if all(w in v.path.lower() or w in v.label.lower() for w in words)]
        if self._key not in IN_ORDER:
            kind = self.sort.currentData()
            if kind == "name":
                rows.sort(key=lambda v: natural_key(v.name))
            else:
                rows.sort(key={"newest": lambda v: -v.added, "oldest": lambda v: v.added, "largest": lambda v: -v.size,
                               "longest": lambda v: -v.duration}[kind])
        return rows

    def _fill(self, keep_place: bool):
        rows = self._rows()
        self.grid.set_videos(rows, keep_place)
        self.sort.setEnabled(self._key not in IN_ORDER)
        title = {KEY_ALL: "All videos", KEY_CONTINUE: "Continue watching", KEY_QUEUE: "Queue",
                 KEY_RECENT: "Recently played", KEY_FAV: "Favourites", KEY_LATER: "Watch list"}.get(self._key)
        if title is None:
            it = self.tree.currentItem()
            title = it.text(0) if it else "Videos"
        self.lbl_title.setText(title)
        self.lbl_count.setText(f"{len(rows):,} video{'' if len(rows) == 1 else 's'}")
        self._update_empty()

    def _update_empty(self):
        if self.grid.videos.rows:
            self.body.setCurrentIndex(0)
            if self._active and QApplication.focusWidget() in (None, self):
                QTimer.singleShot(0, lambda: self.grid.setFocus() if self._active and QApplication.focusWidget() in (None, self) else None)
            return
        if self.search.text().strip():
            text = f"No videos match “{self.search.text().strip()}”"
        elif self._key == KEY_RECENT:
            text = "Videos you play appear here"
        elif self._key == KEY_CONTINUE:
            text = "Videos you stop partway appear here"
        elif self._key == KEY_QUEUE:
            text = "Nothing queued yet. Point at a video and press + to add it."
        elif self._key == KEY_FAV:
            text = "Point at a video and press the star to keep it here."
        elif self._key == KEY_LATER:
            text = "Videos to watch another time: right-click a video, or Ctrl+Shift+W.\nThey leave the list once you've watched them."
        elif not self.library.ready or self.library.scanning:
            text = "Looking for videos…"
        else:
            text = "No videos found here.\nUse Add folder… or Scan this PC to look somewhere else."
        self.empty.setText(text)
        self.body.setCurrentIndex(1)

    # ---------------------------------------------------------------- folder tree
    def _fill_tree(self):
        counts: dict[str, int] = {}
        names: dict[str, str] = {}
        vids = self.library.available()
        for v in vids:
            f = v.folder
            k = os.path.normcase(f)
            counts[k] = counts.get(k, 0) + 1
            names.setdefault(k, f)
        # nested dicts by path part; folders without videos of their own and one subfolder are merged with it
        root: dict = {"kids": {}, "n": 0, "path": ""}
        for k, n in counts.items():
            f = names[k]
            drive, rest = os.path.splitdrive(f)
            parts = [drive + "\\"] + [p for p in rest.split("\\") if p]
            node, path = root, ""
            for part in parts:
                path = os.path.join(path, part) if path else part
                node = node["kids"].setdefault(part.lower(), {"kids": {}, "n": 0, "path": path, "name": part, "total": 0})
                node["total"] += n
            node["n"] = n
        expanded = set()

        def collect(it):
            for i in range(it.childCount()):
                c = it.child(i)
                if c.isExpanded():
                    expanded.add(c.data(0, Qt.UserRole))
                collect(c)
        collect(self.tree.invisibleRootItem())
        first = self.tree.topLevelItemCount() == 0
        self.tree.blockSignals(True)
        self.tree.clear()
        items: dict[str, QTreeWidgetItem] = {}

        def add(parent, key, text, n, tip=""):
            it = QTreeWidgetItem([text, f"{n:,}" if n else ""])
            it.setData(0, Qt.UserRole, key)
            it.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            it.setForeground(1, QColor(theme.TEXT_DIM))
            if tip:
                it.setToolTip(0, tip)
            parent.addChild(it) if isinstance(parent, QTreeWidgetItem) else self.tree.addTopLevelItem(it)
            items[key] = it
            return it

        add(None, KEY_ALL, "All videos", len(vids))
        add(None, KEY_CONTINUE, "Continue watching", 0)
        add(None, KEY_QUEUE, "Queue", len(self.queue))
        self._count_unfinished()
        add(None, KEY_FAV, "Favourites", self.lists.count("favourites"))
        add(None, KEY_LATER, "Watch list", self.lists.count("later"))
        add(None, KEY_RECENT, "Recently played", 0)

        def walk(parent, node, depth):
            for kid in sorted(node["kids"].values(), key=lambda d: natural_key(d["name"])):
                label = kid["name"]
                while not kid["n"] and len(kid["kids"]) == 1:
                    kid = next(iter(kid["kids"].values()))
                    label = label.rstrip("\\") + "\\" + kid["name"]
                if depth == 0 and len(label) > 34 and "\\" in label:
                    label = label[:3] + "…\\" + label.rsplit("\\", 1)[1]
                key = norm(kid["path"])
                it = add(parent, key, label, kid["total"], kid["path"])
                walk(it, kid, depth + 1)
                it.setExpanded(key in expanded or (first and depth == 0))
        head = QTreeWidgetItem(["FOLDERS", ""])
        head.setFlags(Qt.NoItemFlags)
        head.setForeground(0, QColor(theme.TEXT_DIM))
        if root["kids"]:
            self.tree.addTopLevelItem(head)
        walk(None, root, 0)
        if self._key not in items:
            self._key = KEY_ALL
        self.tree.setCurrentItem(items[self._key])
        self.tree.blockSignals(False)

    def _count_unfinished(self):
        it = self.tree.topLevelItem(1)
        if it is not None and it.data(0, Qt.UserRole) == KEY_CONTINUE:
            # an offline network drive would hold everything up, so only files on this PC's drives are checked
            n = sum(1 for p in self.positions.unfinished()[:200]
                    if norm(p) in self.library.videos or scanner.on_network(p) or os.path.exists(p))
            it.setText(1, str(n) if n else "")

    def _on_queue(self):
        n = len(self.queue)
        it = self.tree.topLevelItem(2)
        if it is not None and it.data(0, Qt.UserRole) == KEY_QUEUE:
            it.setText(1, str(n) if n else "")
        self.btn_queue.setVisible(n > 0)
        self.btn_queue.setText(f"Play queue ({n})")
        if self._active:
            if self._key == KEY_QUEUE:
                self._fill(True)
            else:
                self.grid.viewport().update()

    def _on_lists(self):
        for i, key, kind in ((3, KEY_FAV, "favourites"), (4, KEY_LATER, "later")):
            it = self.tree.topLevelItem(i)
            if it is not None and it.data(0, Qt.UserRole) == key:
                n = self.lists.count(kind)
                it.setText(1, f"{n:,}" if n else "")
        if self._active:
            if self._key in (KEY_FAV, KEY_LATER):
                self._fill(True)
            else:
                self.grid.viewport().update()

    def toggle_list(self, kind: str):
        """For the selected videos: all onto the list, or off it when they're all on it."""
        chosen = [v.path for v in self.grid.selected_videos()]
        cur = self.grid.currentIndex().data(ROLE_VIDEO) if self.grid.currentIndex().isValid() else None
        chosen = chosen or ([cur.path] if cur is not None else [])
        if chosen:
            on = not all(self.lists.has(kind, p) for p in chosen)
            self.lists.set(kind, chosen, on)
            where = {"favourites": "favourites", "later": "the watch list"}[kind]
            access.announce(self, f"{'Added to' if on else 'Removed from'} {where}")

    def _toggle_queued(self, path: str):
        if path in self.queue:
            self.queue.remove([path])
        else:
            self.queueRequested.emit([path], False)

    def positions_changed(self):
        self._count_unfinished()
        if self._key == KEY_CONTINUE:
            self._fill(True)
        else:
            self.grid.viewport().update()

    def _on_tree(self, it, _prev=None):
        key = it.data(0, Qt.UserRole) if it else None
        if key and key != self._key:
            self._key = key
            self._fill(False)

    def _tree_menu(self, pos):
        it = self.tree.itemAt(pos)
        key = it.data(0, Qt.UserRole) if it else None
        if not key or key.startswith("*"):
            return
        path = it.toolTip(0)
        m = QMenu(self)
        m.addAction("Open in File Explorer", lambda: os.startfile(path) if os.path.isdir(path) else None)
        own = [f for f in self.library.folders if norm(f) == key]
        if own:
            m.addAction("Stop looking in this folder", lambda: self.library.set_sources(
                [f for f in self.library.folders if f not in own], self.library.whole_pc, scan=False))
        m.exec(self.tree.viewport().mapToGlobal(pos))

    # ---------------------------------------------------------------- thumbnails
    def _request_details(self):
        if not self._active:
            return
        model = self.grid.videos
        want = []
        for v in self.grid.visible_videos():
            key = norm(v.path)
            if v.cloud or not sources.is_file(v.path) or (v.size == 0 and v.mtime == 0) or key in model.failed or (v.duration >= 0 and model.thumb(key) is not None):
                continue
            want.append(v)
        lengths = []
        if self.sort.currentData() == "longest" and self._key not in IN_ORDER:
            lengths = [v for v in model.rows if v.duration < 0 and not v.cloud and sources.is_file(v.path)]
        self.details.want(want, lengths)

    def _on_details(self, key, dur, w, h, img):
        self.library.set_details(key, dur, w, h)
        model = self.grid.videos
        i = model.index_of.get(key)
        if i is not None:  # covers recently played videos outside the library too
            v = model.rows[i]
            v.duration, v.width, v.height = dur, w, h
        if img is not None:
            if img.isNull():
                model.failed.add(key)
            else:
                model.set_thumb(key, QPixmap.fromImage(img))
        model.touch(key)
        if img is None and not self._resort.isActive():
            self._resort.start()

    # ---------------------------------------------------------------- actions
    def _mark(self, path: str, watched: bool):
        self.positions.mark(path, watched)
        self.positions.save()
        if watched:
            self.lists.finished(path)
        self.positions_changed()

    def _play(self, path: str, restart: bool = False):
        if not sources.exists(path):
            QMessageBox.information(self, "Lyrelight", "This disc isn't there." if sources.is_disc(path) else
                                    f"This video isn't there any more:\n{path}")
            self.library.forget(path)
            return
        (self.restartRequested if restart else self.openRequested).emit(path)

    def _grid_menu(self, pos):
        idx = self.grid.indexAt(pos)
        v = idx.data(ROLE_VIDEO) if idx.isValid() else None
        if v is None:
            return
        self.grid.end_preview()
        where = self.positions.get(v.path)
        m = QMenu(self)
        chosen = [x.path for x in self.grid.selected_videos()]
        if len(chosen) > 1 and v.path in chosen:
            m.addAction(f"Play these {len(chosen)} in a row", lambda: self.playQueueRequested.emit(chosen))
            m.addAction(f"Add these {len(chosen)} to the queue", lambda: self.queueRequested.emit(chosen, False))
            m.addSeparator()
            for kind, where_ in (("favourites", "favourites"), ("later", "the watch list")):
                on = all(self.lists.has(kind, x) for x in chosen)
                m.addAction(f"{'Remove from' if on else 'Add to'} {where_}", lambda k=kind, o=on: self.lists.set(k, chosen, not o))
            m.addSeparator()
            m.addAction("Mark as watched", lambda: [self._mark(x, True) for x in chosen])
            m.addAction("Mark as not watched", lambda: [self._mark(x, False) for x in chosen])
            m.exec(self.grid.viewport().mapToGlobal(pos))
            return
        if where is not None and not where.done:
            m.addAction(f"Continue at {length_text(where.pos)}", lambda: self._play(v.path))
            m.addAction("Play from the beginning", lambda: self._play(v.path, restart=True))
            m.addAction("Remove from Continue watching", lambda: self._mark(v.path, False))
        else:
            m.addAction("Play", lambda: self._play(v.path))
        m.addAction("Play in movie mode", lambda: self.movieRequested.emit(v.path))
        m.addSeparator()
        m.addAction("Play next", lambda: self.queueRequested.emit([v.path], True))
        if v.path in self.queue:
            m.addAction("Remove from the queue", lambda: self.queue.remove([v.path]))
        else:
            m.addAction("Add to the queue", lambda: self.queueRequested.emit([v.path], False))
        m.addSeparator()
        for kind, where_ in (("favourites", "favourites"), ("later", "the watch list")):
            on = self.lists.has(kind, v.path)
            m.addAction(f"{'Remove from' if on else 'Add to'} {where_}", lambda k=kind, o=on: self.lists.set(k, [v.path], not o))
        m.addSeparator()
        if where is None or not where.done:
            m.addAction("Mark as watched", lambda: self._mark(v.path, True))
        else:
            m.addAction("Mark as not watched", lambda: self._mark(v.path, False))
        m.addSeparator()
        if not sources.is_file(v.path):
            if sources.is_link(v.path):
                m.addAction("Copy link", lambda: QGuiApplication.clipboard().setText(v.path))
            if self._key == KEY_RECENT:
                m.addAction("Remove from this list", lambda: self._forget_recent(v.path))
            m.exec(self.grid.viewport().mapToGlobal(pos))
            return
        m.addAction("Add to the editor", lambda: self.editRequested.emit(v.path))
        m.addSeparator()
        m.addAction("Show in File Explorer", lambda: subprocess.Popen(f'explorer /select,"{os.path.normpath(v.path)}"'))
        m.addAction("Copy path", lambda: QGuiApplication.clipboard().setText(os.path.normpath(v.path)))
        m.exec(self.grid.viewport().mapToGlobal(pos))

    def _on_sort(self):
        self.qs.setValue("browser/sort", self.sort.currentData())
        self._fill(False)

    def _on_zoom(self, px):
        self.qs.setValue("browser/size", px)
        self.grid.set_target(px)

    def _focus_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def eventFilter(self, obj, e):
        if obj is self.search and e.type() == QEvent.KeyPress:
            if e.key() == Qt.Key_Escape:
                self.search.clear()
                self.grid.setFocus()
                return True
            if e.key() in (Qt.Key_Down, Qt.Key_Return, Qt.Key_Enter) and self.grid.videos.rows:
                self.grid.setFocus()
                if not self.grid.currentIndex().isValid():
                    self.grid.setCurrentIndex(self.grid.videos.index(0))
                return True
        if obj is self.grid.viewport() and e.type() == QEvent.Wheel and e.modifiers() & Qt.ControlModifier:
            self.zoom.setValue(self.zoom.value() + (20 if e.angleDelta().y() > 0 else -20))
            return True
        return super().eventFilter(obj, e)
