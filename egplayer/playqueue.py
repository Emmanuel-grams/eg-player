"""The video queue: what plays next, back to back, and the panel that shows it over the video."""
from __future__ import annotations

import os
import random

from PySide6.QtCore import QEvent, QObject, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QStyle,
                               QStyledItemDelegate, QVBoxLayout)

from . import access, sources, theme
from .library import Details, Video
from .positions import norm
from .slidepanel import SlidePanel

REPEATS = ("off", "all", "one")


class PlayQueue(QObject):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items: list[str] = []
        self.repeat = "off"
        self._played: set[str] = set()

    def __len__(self):
        return len(self.items)

    def index(self, path: str) -> int:
        key = norm(path) if path else ""
        return next((i for i, p in enumerate(self.items) if norm(p) == key), -1)

    def __contains__(self, path: str) -> bool:
        return self.index(path) >= 0

    def add(self, files: list[str], after: str | None = None) -> int:
        """At the end, or right after the video `after` ("play next"). A video already waiting moves there instead.
        Returns how many are new."""
        new = sum(f not in self for f in files)
        keys = {norm(f) for f in files} - ({norm(after)} if after else set())
        files = [f for f in dict.fromkeys(files) if norm(f) in keys]
        if after is None:
            self.items += [f for f in files if f not in self]
        else:
            rest = [p for p in self.items if norm(p) not in keys]
            at = next((i + 1 for i, p in enumerate(rest) if norm(p) == norm(after)), 0)
            self.items = rest[:at] + files + rest[at:]
        self._played -= keys
        self.changed.emit()
        return new

    def remove(self, files: list[str]):
        keys = {norm(f) for f in files}
        self.items = [p for p in self.items if norm(p) not in keys]
        self.changed.emit()

    def set_order(self, files: list[str]):
        if files != self.items and sorted(map(norm, files)) == sorted(map(norm, self.items)):
            self.items = files
            self.changed.emit()

    def clear(self):
        self.items = []
        self._played.clear()
        self.changed.emit()

    def shuffle(self, current: str = ""):
        """Mixes up what's still to come."""
        i = self.index(current) + 1
        rest = self.items[i:]
        random.shuffle(rest)
        self.items = self.items[:i] + rest
        self.changed.emit()

    def next_repeat(self):
        self.repeat = REPEATS[(REPEATS.index(self.repeat) + 1) % 3]
        self.changed.emit()

    def opened(self, path: str):
        if path in self:
            self._played.add(norm(path))
        self.changed.emit()

    def following(self, path: str, step: int = 1) -> str | None:
        """The video after (or before) `path`. While watching something that isn't queued: the first one waiting."""
        n, i = len(self.items), self.index(path)
        if not n:
            return None
        if i < 0:
            return next((p for p in self.items if norm(p) not in self._played and sources.there(p)), None) if step > 0 else None
        for k in range(1, n + (self.repeat == "all")):
            j = i + k * step
            if not 0 <= j < n:
                if self.repeat != "all":
                    return None
                j %= n
            if sources.there(self.items[j]):
                return self.items[j]
        return None


# ------------------------------------------------------------------------------------------- the panel
ROW_H, PIC_W, PIC_H = 84, 112, 63


class _Rows(QStyledItemDelegate):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self._name = theme.ui_font()
        self._name.setPixelSize(13)
        self._name.setWeight(QFont.DemiBold)
        self._dim = theme.ui_font()
        self._dim.setPixelSize(11)

    def sizeHint(self, opt, idx):
        return QSize(200, ROW_H)

    @staticmethod
    def cross(r: QRect) -> QRect:
        return QRect(r.right() - 34, r.center().y() - 13, 26, 26)

    def paint(self, p: QPainter, opt, idx):
        path = idx.data(Qt.UserRole)
        r = opt.rect.adjusted(6, 2, -6, -2)
        hover = bool(opt.state & QStyle.State_MouseOver)
        now = norm(path) == self.panel.current_key
        p.save()
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        if now or hover or opt.state & QStyle.State_Selected:
            p.setPen(QPen(QColor(theme.FOCUS), 2) if opt.state & QStyle.State_HasFocus else Qt.NoPen)
            p.setBrush(QColor(255, 122, 61, 38) if now else QColor(theme.pick("#12ffffff", theme.HOVER)))
            p.drawRoundedRect(QRectF(r), 8, 8)
        if now:
            p.setBrush(QColor(theme.ACCENT))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(QRectF(r.left(), r.top() + 14, 3, r.height() - 28), 1.5, 1.5)
        pic = QRect(r.left() + 12, r.center().y() - PIC_H // 2, PIC_W, PIC_H)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(pic), 5, 5)
        p.fillPath(shape, QColor(theme.pick("#0a0a0c", "#e2e2e7")))
        pm = self.panel.pictures.get(norm(path))
        if pm is not None and not pm.isNull():
            p.save()
            p.setClipPath(shape)
            s = max(pic.width() / pm.width(), pic.height() / pm.height()) if pm.width() > pm.height() \
                else min(pic.width() / pm.width(), pic.height() / pm.height())
            w, h = pm.width() * s, pm.height() * s
            p.drawPixmap(QRectF(pic.center().x() - w / 2, pic.center().y() - h / 2, w, h), pm, QRectF(pm.rect()))
            p.restore()
        elif not sources.is_file(path):
            p.setFont(theme.icon_font(22))
            p.setPen(QColor(theme.pick("#4c4c54", "#a3a3ab")))
            p.drawText(pic, Qt.AlignCenter, theme.ICONS["cloud" if sources.is_link(path) else "movie"] if theme.icon_families() else "▶")
        sec = self.panel.lengths.get(norm(path), 0)
        if sec > 0:
            from .browser import length_text
            t = length_text(sec)
            p.setFont(self._dim)
            w = QFontMetrics(self._dim).horizontalAdvance(t) + 8
            b = QRectF(pic.right() - w - 3, pic.bottom() - 18, w, 15)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 190))
            p.drawRoundedRect(b, 3, 3)
            p.setPen(QColor("#f0f0f0"))
            p.drawText(b, Qt.AlignCenter, t)
        x = pic.right() + 12
        box = QRect(x, pic.top(), r.right() - x - (36 if hover else 10), PIC_H)
        p.setFont(self._name)
        p.setPen(QColor(theme.BRIGHT if now else theme.TEXT))
        name = sources.title(path)
        fm = QFontMetrics(self._name)
        lines, rest = [], name
        while rest and len(lines) < 2:
            n = len(rest)
            while n > 1 and fm.horizontalAdvance(rest[:n]) > box.width():
                n -= 1
            if n < len(rest):
                cut = rest.rfind(" ", 0, n + 1)
                n = cut if cut > 4 else n
            lines.append(rest[:n].strip())
            rest = rest[n:].strip()
        if rest:
            lines[-1] = fm.elidedText(lines[-1] + " " + rest, Qt.ElideRight, box.width())
        y = box.top() + (box.height() - (len(lines) * 17 + 17)) // 2
        for ln in lines:
            p.drawText(QRect(x, y, box.width(), 17), Qt.AlignLeft | Qt.AlignVCenter, ln)
            y += 17
        p.setFont(self._dim)
        p.setPen(QColor(theme.ACCENT_TEXT if now else theme.TEXT_DIM))
        p.drawText(QRect(x, y + 1, box.width(), 16), Qt.AlignLeft | Qt.AlignVCenter,
                   "Now playing" if now else QFontMetrics(self._dim).elidedText(sources.place(path), Qt.ElideRight, box.width()))
        if hover:
            c = self.cross(r)
            p.setFont(theme.icon_font(11))
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(c, Qt.AlignCenter, theme.ICONS["close"] if theme.icon_families() else "×")
        p.restore()


class _List(QListWidget):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.setObjectName("queueList")
        self.setItemDelegate(_Rows(panel))
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName("Queue")
        self.setAccessibleDescription("Return plays, Delete removes, Alt with the up or down arrow moves")

    def event(self, e):
        if e.type() == QEvent.ShortcutOverride and (e.key() in (Qt.Key_Delete, Qt.Key_Backspace) or (
                e.modifiers() == Qt.AltModifier and e.key() in (Qt.Key_Up, Qt.Key_Down))):
            e.accept()  # these are for the list while the keyboard is on it
            return True
        return super().event(e)

    def keyPressEvent(self, e):
        it, i = self.currentItem(), self.currentRow()
        if it is None:
            super().keyPressEvent(e)
            return
        path = it.data(Qt.UserRole)
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.panel.play.emit(path)
        elif e.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.panel.queue.remove([path])
            self.setCurrentRow(min(i, self.count() - 1))
            access.announce(self, "Removed")
        elif e.modifiers() == Qt.AltModifier and e.key() in (Qt.Key_Up, Qt.Key_Down):
            j = i + (1 if e.key() == Qt.Key_Down else -1)
            if 0 <= j < self.count():
                items = list(self.panel.queue.items)
                items.insert(j, items.pop(i))
                self.panel.queue.set_order(items)
                self.setCurrentRow(j)
                access.announce(self, f"Now number {j + 1}")
        else:
            super().keyPressEvent(e)

    def mouseReleaseEvent(self, e):
        it = self.itemAt(e.position().toPoint())
        cross = it is not None and _Rows.cross(self.visualItemRect(it).adjusted(6, 2, -6, -2)).contains(e.position().toPoint())
        dragging = self.state() == QAbstractItemView.DraggingState
        super().mouseReleaseEvent(e)
        if e.button() != Qt.LeftButton or it is None or dragging:
            return
        path = it.data(Qt.UserRole)
        if cross:
            self.panel.queue.remove([path])
        else:
            self.panel.play.emit(path)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            super().dragMoveEvent(e)

    def dropEvent(self, e):
        if e.mimeData().hasUrls():
            self.panel.filesDropped.emit(sources.dropped(e.mimeData()))
            e.acceptProposedAction()
            return
        super().dropEvent(e)
        QTimer.singleShot(0, lambda: self.panel.queue.set_order([self.item(i).data(Qt.UserRole) for i in range(self.count())]))


class QueuePanel(SlidePanel):
    play = Signal(str)
    filesDropped = Signal(list)
    openRequested = Signal()
    saveRequested = Signal()

    def __init__(self, queue: PlayQueue, viewer):
        super().__init__(viewer, "queuePanel")
        self.queue = queue
        self.current_key = ""
        self.pictures: dict[str, QPixmap] = {}
        self.lengths: dict[str, float] = {}
        self._details = Details(self, workers=1)
        self._details.ready.connect(self._on_details)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 14, 4, 8)
        lay.setSpacing(6)
        head = QHBoxLayout()
        head.setContentsMargins(12, 0, 8, 0)
        self.title = QLabel("Queue")
        self.title.setObjectName("queueTitle")
        self.count = QLabel()
        self.count.setProperty("dim", True)
        head.addWidget(self.title)
        head.addWidget(self.count)
        head.addStretch(1)
        self.btn_shuffle = theme.icon_button("shuffle", "Shuffle what's still to come", 14)
        self.btn_repeat = theme.icon_button("repeat", "", 14)
        self.btn_load = theme.icon_button("open", "Add a playlist file to the queue…", 14)
        self.btn_save = theme.icon_button("save", "Save the queue as a playlist…", 14)
        self.btn_clear = theme.icon_button("delete", "Clear the queue", 14)
        self.btn_close = theme.icon_button("close", "Close (Q)", 12)
        for b in (self.btn_shuffle, self.btn_repeat, self.btn_load, self.btn_save, self.btn_clear, self.btn_close):
            head.addWidget(b)
        lay.addLayout(head)
        self.list = _List(self)
        lay.addWidget(self.list, 1)
        self.empty = QLabel("Nothing queued yet.\n\nIn the media browser, point at a video and press +,\n"
                            "or drop video files here.")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setProperty("dim", True)
        lay.addWidget(self.empty, 1)
        self.btn_shuffle.clicked.connect(lambda: self.queue.shuffle(self.current_key))
        self.btn_repeat.clicked.connect(self.queue.next_repeat)
        self.btn_load.clicked.connect(self.openRequested)
        self.btn_save.clicked.connect(self.saveRequested)
        self.btn_clear.clicked.connect(self.queue.clear)
        self.btn_close.clicked.connect(self.close_panel)
        access.make_keyboard(self)
        self.setAcceptDrops(True)
        queue.changed.connect(self.refresh)
        self.refresh()

    def on_open(self):
        self.refresh()

    # ---- contents
    def set_current(self, path: str):
        self.current_key = norm(path) if path else ""
        self.list.viewport().update()

    def refresh(self):
        q = self.queue
        self.count.setText(f"{len(q)} video{'' if len(q) == 1 else 's'}" if len(q) else "")
        tip = {"off": "Repeat: off", "all": "Repeat: the whole queue", "one": "Repeat: this video"}[q.repeat]
        self.btn_repeat.setToolTip(tip)
        self.btn_repeat.setAccessibleName(tip)
        theme.set_button_icon(self.btn_repeat, "repeat_one" if q.repeat == "one" else "repeat")
        self.btn_repeat.setStyleSheet(f"color: {theme.ACCENT};" if q.repeat != "off" else "")
        self.btn_shuffle.setEnabled(len(q) > 2)
        self.btn_clear.setEnabled(bool(len(q)))
        self.btn_save.setEnabled(bool(len(q)))
        self.list.setVisible(bool(len(q)))
        self.empty.setVisible(not len(q))
        if [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())] != q.items:
            at = self.list.verticalScrollBar().value()
            self.list.clear()
            for f in q.items:
                it = QListWidgetItem()
                it.setData(Qt.UserRole, f)
                it.setToolTip(f)
                it.setData(Qt.AccessibleTextRole, sources.title(f))
                self.list.addItem(it)
            self.list.verticalScrollBar().setValue(at)
        if self.isVisible():
            self._want()

    def _want(self):
        want = []
        for f in self.queue.items:
            if not sources.is_file(f):
                self.pictures[norm(f)] = QPixmap()
            elif norm(f) not in self.pictures:
                try:
                    st = os.stat(f)
                    want.append(Video(f, st.st_size, int(st.st_mtime), 0))
                except OSError:
                    self.pictures[norm(f)] = QPixmap()
        self._details.want(want)

    def _on_details(self, key, dur, w, h, img):
        self.lengths[key] = dur
        self.pictures[key] = QPixmap.fromImage(img) if img is not None and not img.isNull() else QPixmap()
        self.list.viewport().update()

    def shutdown(self):
        self._details.shutdown()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.filesDropped.emit(sources.dropped(e.mimeData()))
        e.acceptProposedAction()
