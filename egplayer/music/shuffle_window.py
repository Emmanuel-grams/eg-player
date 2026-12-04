"""Choose what to shuffle: albums, artists, genres, folders, playlists or decades, as many as wanted and of several kinds; their
songs then go into the queue, shuffled as Shuffle is set. What's in the lists comes from shuffles.py."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton, QStackedWidget, QStyle, QStyledItemDelegate, QVBoxLayout)

from .. import access, motion, theme
from . import shuffles
from .ui import count, font, long_time

ROLE = Qt.UserRole + 1   # the Choice


class Rows(QStyledItemDelegate):
    """A row: its tick, a cover for albums and artists, the name and what it holds. A click anywhere on it, or Space, ticks it."""

    def __init__(self, picker: "ShufflePicker"):
        super().__init__(picker)
        self.picker = picker
        self._scaled: dict[str, QPixmap] = {}

    def sizeHint(self, option, index):
        return QSize(200, 52 if self.picker.with_covers else 44)

    def cover(self, name: str, side: int) -> QPixmap | None:
        if not name:
            return None
        got = self._scaled.get(name)
        if got is None:
            big = self.picker.page.covers.get(name)
            if big is None or big.isNull():
                return None
            dpr = self.picker.devicePixelRatioF()
            got = big.scaled(int(side * dpr), int(side * dpr), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            got.setDevicePixelRatio(dpr)
            if len(self._scaled) > 600:
                self._scaled.clear()
            self._scaled[name] = got
        return got

    def paint(self, p: QPainter, option, index):
        c: shuffles.Choice = index.data(ROLE)
        if c is None:
            return
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(option.rect).adjusted(2, 1, -2, -1)
        on = self.picker.is_on(index)
        hover = bool(option.state & QStyle.State_MouseOver)
        current = bool(option.state & QStyle.State_HasFocus)
        accent = QColor(theme.ACCENT)
        if on:
            soft = QColor(accent)
            soft.setAlpha(40)
            p.setPen(QPen(accent, 2) if theme.HIGH else Qt.NoPen)
            p.setBrush(soft)
            p.drawRoundedRect(r, 5, 5)
        elif hover:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 14) if theme.dark() else QColor(theme.HOVER))
            p.drawRoundedRect(r, 5, 5)
        if current and self.picker.list.hasFocus():
            p.setPen(QPen(QColor(theme.TEXT), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(.5, .5, -.5, -.5), 5, 5)
        # the tick
        box = QRectF(r.left() + 12, r.center().y() - 8, 16, 16)
        if on:
            p.setPen(Qt.NoPen)
            p.setBrush(accent)
            p.drawRoundedRect(box, 4, 4)
            tick = QPainterPath()
            tick.moveTo(box.left() + 4, box.center().y() + .5)
            tick.lineTo(box.left() + 7, box.bottom() - 4.5)
            tick.lineTo(box.right() - 3.5, box.top() + 4.5)
            p.setPen(QPen(QColor("#141414"), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            p.drawPath(tick)
        else:
            p.setPen(QPen(QColor(theme.TEXT_DIM), 1.2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(box.adjusted(.5, .5, -.5, -.5), 4, 4)
        x = box.right() + 12
        if self.picker.with_covers:
            side = r.height() - 12
            place = QRectF(x, r.top() + 6, side, side)
            clip = QPainterPath()
            clip.addRoundedRect(place, 4, 4)
            pm = self.cover(c.cover, int(side))
            if pm is not None:
                p.setClipPath(clip)
                w, h = pm.width() / pm.devicePixelRatio(), pm.height() / pm.devicePixelRatio()
                p.drawPixmap(QRectF(place.center().x() - w / 2, place.center().y() - h / 2, w, h), pm, QRectF(pm.rect()))
                p.setClipping(False)
            else:   # no cover: a note in its place
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(theme.PANEL_2))
                p.drawPath(clip)
                p.setFont(theme.icon_font(int(side * .42)))
                p.setPen(QColor(theme.TEXT_DIM))
                p.drawText(place, Qt.AlignCenter, theme.ICONS["note"])
            x = place.right() + 10
        width = r.right() - 12 - x
        f1, f2 = font(13), font(11.5)
        mid = r.center().y()
        p.setFont(f1)
        p.setPen(QColor(theme.TEXT))
        fm1 = p.fontMetrics()
        p.drawText(QRectF(x, mid - fm1.height() - 0.5, width, fm1.height()), Qt.AlignLeft | Qt.AlignVCenter,
                   fm1.elidedText(c.name, Qt.ElideRight, int(width)))
        p.setFont(f2)
        p.setPen(QColor(theme.TEXT_DIM))
        fm2 = p.fontMetrics()
        p.drawText(QRectF(x, mid + 1.5, width, fm2.height()), Qt.AlignLeft | Qt.AlignVCenter,
                   fm2.elidedText(c.detail, Qt.ElideMiddle if self.picker.kind == "folders" else Qt.ElideRight, int(width)))
        p.restore()

    def editorEvent(self, event, model, option, index):
        t = event.type()
        if t == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton and option.rect.contains(event.position().toPoint()):
            self.picker.toggle(index)
            return True
        if t in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick) and event.button() == Qt.LeftButton:
            return t == QEvent.MouseButtonDblClick
        if t == QEvent.KeyPress and event.key() in (Qt.Key_Space, Qt.Key_Select):
            self.picker.toggle(index)
            return True
        return False


class ShufflePicker(QDialog):
    """exec(); then picks_made(), ids (the songs, each once), adding (after the queue, or in its place) and title_for()"""

    def __init__(self, page, kind: str = "albums"):
        super().__init__(page.window())
        self.page, self.lib = page, page.lib
        self.kind = kind if kind in dict(shuffles.KINDS) else "albums"
        self.picks: dict[str, dict] = {k: {} for k, _ in shuffles.KINDS}   # kind: {key: Choice}
        self.ids: list[int] = []
        self.adding = False
        self._lists: dict[str, list[shuffles.Choice]] = {}
        self.setWindowTitle("Choose what to shuffle")
        self.setMinimumSize(540, 520)
        self.resize(640, 700)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        head = QLabel("Choose what to shuffle")
        head.setFont(font(16, QFont.DemiBold))
        note = QLabel("Their songs go into the queue, shuffled as Shuffle is set: by song, by album or by artist. Choose from more than "
                      "one list if you like.")
        note.setWordWrap(True)
        note.setProperty("dim", True)
        lay.addWidget(head)
        lay.addWidget(note)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.kinds = QButtonGroup(self)
        self.kind_buttons: dict[str, QPushButton] = {}
        for k, text in shuffles.KINDS:
            b = QPushButton(text)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setAutoDefault(False)
            b.setFocusPolicy(Qt.TabFocus)
            b.clicked.connect(lambda _=False, k=k: self.show_kind(k))
            self.kinds.addButton(b)
            self.kind_buttons[k] = b
            row.addWidget(b, 1)
        lay.addLayout(row)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search the list")
        self.search.textChanged.connect(self._filter)
        self.search.installEventFilter(self)
        lay.addWidget(self.search)
        self.list = QListWidget()
        self.list.setAccessibleName("What can be chosen")
        self.list.setItemDelegate(Rows(self))
        self.list.setMouseTracking(True)
        self.list.setUniformItemSizes(True)
        self.list.setSelectionMode(QAbstractItemView.NoSelection)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        theme.styled(self.list, lambda: f"QListWidget {{ background: {theme.BG}; border: 1px solid {theme.BORDER}; border-radius: 6px; padding: 4px; }}")
        self.list.itemChanged.connect(self._changed)
        self.empty = QLabel("")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty.setProperty("dim", True)
        self.stack = motion.pages(QStackedWidget(), 0)
        self.stack.addWidget(self.list)
        self.stack.addWidget(self.empty)
        lay.addWidget(self.stack, 1)
        row = QHBoxLayout()
        self.btn_all = QPushButton("Choose all shown")
        self.btn_none = QPushButton("Clear all")
        for b in (self.btn_all, self.btn_none):
            b.setAutoDefault(False)
            row.addWidget(b)
        self.btn_all.clicked.connect(self.choose_shown)
        self.btn_none.clicked.connect(self.clear)
        row.addStretch(1)
        self.summary = QLabel("")
        self.summary.setProperty("dim", True)
        self.summary.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(self.summary)
        lay.addLayout(row)
        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_add = QPushButton("Add to the queue")
        self.btn_play = QPushButton("Play shuffled")
        self.btn_play.setProperty("accent", True)
        self.btn_play.setDefault(True)
        self.btn_cancel.setAutoDefault(False)
        self.btn_add.setAutoDefault(False)
        self.btn_add.setToolTip("After what's in the queue, which stays as it is")
        for b in (self.btn_cancel, self.btn_add, self.btn_play):
            row.addWidget(b)
        lay.addLayout(row)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_add.clicked.connect(lambda: self._done(True))
        self.btn_play.clicked.connect(lambda: self._done(False))
        self._sum = QTimer(self, singleShot=True, interval=120, timeout=self._summarize)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=lambda: (self.search.setFocus(), self.search.selectAll()))
        page.covers.ready.connect(self._cover_ready)
        self.show_kind(self.kind)
        self._summarize()
        access.make_keyboard(self)
        self.list.setFocus()

    # ---------------------------------------------------------------- the lists
    @property
    def with_covers(self) -> bool:
        return self.kind in ("albums", "artists")

    def show_kind(self, kind: str):
        self.kind = kind
        self.kind_buttons[kind].setChecked(True)
        choices = self._lists.get(kind)
        if choices is None:
            choices = self._lists[kind] = shuffles.choices(self.lib, kind)
        self.list.blockSignals(True)
        self.list.clear()
        chosen = self.picks[kind]
        for c in choices:
            it = QListWidgetItem(c.name)
            it.setData(ROLE, c)
            it.setData(Qt.AccessibleTextRole, f"{c.name}, {c.detail}")
            it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if c.key in chosen else Qt.Unchecked)
            self.list.addItem(it)
        self.list.blockSignals(False)
        self.list.setCurrentRow(0)
        self.search.setPlaceholderText(f"Search {dict(shuffles.KINDS)[kind].lower()}")
        self._filter(self.search.text())

    def _filter(self, text: str):
        words = text.casefold().split()
        shown = 0
        for i in range(self.list.count()):
            it = self.list.item(i)
            c = it.data(ROLE)
            hay = f"{c.name} {c.detail}".casefold()
            hide = bool(words) and not all(w in hay for w in words)
            it.setHidden(hide)
            shown += not hide
        name = dict(shuffles.KINDS)[self.kind].lower()
        if self.list.count() == 0:
            self.empty.setText({"playlists": "There are no playlists yet. Make one from a song's menu: Add to playlist → New playlist.",
                                "decades": "No song here has a year in its tags."}.get(self.kind, f"There are no {name} yet."))
            self.stack.setCurrentWidget(self.empty)
        elif shown == 0:
            self.empty.setText("Nothing found.")
            self.stack.setCurrentWidget(self.empty)
        else:
            self.stack.setCurrentWidget(self.list)
        self.btn_all.setEnabled(shown > 0)

    def _cover_ready(self, _name: str):
        if self.with_covers:
            self.list.viewport().update()

    # ---------------------------------------------------------------- choosing
    def is_on(self, index) -> bool:
        """Whether a row is ticked: as its item says (the model's data is a plain number here, not Qt.Checked)"""
        it = self.list.item(index.row())
        return it is not None and it.checkState() == Qt.Checked

    def toggle(self, index):
        it = self.list.item(index.row())
        if it is not None:
            it.setCheckState(Qt.Unchecked if it.checkState() == Qt.Checked else Qt.Checked)

    def _changed(self, it: QListWidgetItem):
        c = it.data(ROLE)
        if it.checkState() == Qt.Checked:
            self.picks[self.kind][c.key] = c
        else:
            self.picks[self.kind].pop(c.key, None)
        self._sum.start()

    def choose_shown(self):
        self.list.blockSignals(True)
        for i in range(self.list.count()):
            it = self.list.item(i)
            if not it.isHidden():
                it.setCheckState(Qt.Checked)
                c = it.data(ROLE)
                self.picks[self.kind][c.key] = c
        self.list.blockSignals(False)
        self.list.viewport().update()
        self._sum.start()

    def clear(self):
        for v in self.picks.values():
            v.clear()
        self.list.blockSignals(True)
        for i in range(self.list.count()):
            self.list.item(i).setCheckState(Qt.Unchecked)
        self.list.blockSignals(False)
        self.list.viewport().update()
        self._sum.start()

    def keys(self) -> dict[str, list]:
        return {k: list(v) for k, v in self.picks.items() if v}

    def picks_made(self) -> bool:
        return any(self.picks.values())

    def _summarize(self):
        made = self.keys()
        for k, b in self.kind_buttons.items():
            n = len(self.picks[k])
            b.setText(dict(shuffles.KINDS)[k] + (f" · {n:,}" if n else ""))
        if not made:
            self.ids = []
            self.summary.setText("Nothing chosen yet")
        else:
            self.ids = shuffles.ids_for(self.lib, made)
            n = len(self.ids)
            self.summary.setText(f"{shuffles.describe(made)}: {count(n, 'song')}" + (f", {long_time(shuffles.length(self.lib, self.ids))}" if n else ""))
        self.btn_play.setEnabled(bool(self.ids))
        self.btn_add.setEnabled(bool(self.ids))
        self.btn_none.setEnabled(bool(made))

    def title_for(self) -> str:
        """What it plays from, as the queue shows it"""
        chosen = [c for v in self.picks.values() for c in v.values()]
        if len(chosen) == 1:
            return chosen[0].name
        return shuffles.describe(self.keys())

    def _done(self, adding: bool):
        if self._sum.isActive():
            self._sum.stop()
            self._summarize()
        if self.ids:
            self.adding = adding
            self.accept()

    # ---------------------------------------------------------------- keys
    def eventFilter(self, obj, e):
        if obj is self.search and e.type() == QEvent.KeyPress and e.key() in (Qt.Key_Down, Qt.Key_PageDown) and self.list.count():
            self.list.setFocus()
            return True
        return super().eventFilter(obj, e)
