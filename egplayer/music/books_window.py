"""The Audiobooks window: the books in the library (books.py), each going on where it was left, at a speed of its own; their parts
or chapters, a sleep timer, back and forward by 30 seconds. They're never among the songs."""
from __future__ import annotations

import os
import sqlite3
import threading

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMenu, QProgressBar, QPushButton, QSplitter, QVBoxLayout, QWidget)

from .. import access, paths, theme
from . import books, tags
from .ui import clock, count, font, long_time

SHOW = (("all", "All books"), ("on", "Going on"), ("new", "Not begun"), ("done", "Finished"))
SLEEP = ((0, "Sleep timer: off"), (15, "Sleep in 15 minutes"), (30, "Sleep in 30 minutes"), (45, "Sleep in 45 minutes"),
         (60, "Sleep in 1 hour"), (90, "Sleep in 1½ hours"), (-1, "Stop at the end of this chapter"))
BIG, SMALL = 168, 52
EMPTY = ("No audiobooks yet. Files ending in .m4b, those whose genre is Audiobook, and those in a folder called Audiobooks come "
         "here from the folders music is looked for in. Right-click songs and choose This is an audiobook to move them here.")


def _left(b: books.Book) -> str:
    if b.done:
        return "Finished"
    heard = b.heard()
    if not b.place or heard < 1:
        return f"{long_time(b.duration)}, not begun"
    return f"{long_time(max(0.0, b.duration - heard))} left"


class BooksWindow(QWidget):
    _cover = Signal(str, QImage)              # a book's key, its picture
    _chapters = Signal(str, object)           # a book's key, {path: chapters found}

    def __init__(self, page):
        super().__init__(None, Qt.Window)
        self.page, self.qs, self.lib, self.bp = page, page.qs, page.lib, page.books
        self.setWindowTitle(f"Audiobooks — {paths.APP_NAME}")
        self.resize(980, 640)
        self.quitting = False
        self.all: list[books.Book] = []
        self.book: books.Book | None = None
        self.rows: list = []
        self._covers: dict[str, QImage] = {}
        self._asked: set[str] = set()
        self._probing: set[str] = set()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        top = QHBoxLayout()
        head = QLabel("Audiobooks")
        head.setFont(font(15, QFont.DemiBold))
        top.addWidget(head)
        self.info = QLabel("")
        self.info.setProperty("dim", True)
        top.addWidget(self.info)
        top.addStretch(1)
        self.show_kind = QComboBox()
        self.show_kind.setAccessibleName("Which books")
        for k, t in SHOW:
            self.show_kind.addItem(t, k)
        self.show_kind.setCurrentIndex(max(0, self.show_kind.findData(str(self.qs.value("books/show", "all")))))
        self.show_kind.currentIndexChanged.connect(self._fill)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search books")
        self.search.setAccessibleName("Search books")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(260)
        self.search.textChanged.connect(self._fill)
        top.addWidget(self.show_kind)
        top.addWidget(self.search)
        lay.addLayout(top)

        split = QSplitter(Qt.Horizontal)
        self.list = QListWidget()
        self.list.setAccessibleName("Audiobooks")
        self.list.setIconSize(QSize(SMALL, SMALL))
        self.list.setSpacing(2)
        self.list.setUniformItemSizes(True)
        self.list.currentItemChanged.connect(lambda *_: self._chosen())
        self.list.itemActivated.connect(lambda _i: self.go_on())
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        split.addWidget(self.list)
        self.empty = QLabel(EMPTY)
        self.empty.setWordWrap(True)
        self.empty.setProperty("dim", True)
        self.empty.setAlignment(Qt.AlignCenter)

        right = QWidget()
        r = QVBoxLayout(right)
        r.setContentsMargins(12, 0, 0, 0)
        r.setSpacing(8)
        about = QHBoxLayout()
        about.setSpacing(14)
        self.cover = QLabel()
        self.cover.setFixedSize(BIG, BIG)
        self.cover.setAlignment(Qt.AlignCenter)
        about.addWidget(self.cover, 0, Qt.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(4)
        self.title = QLabel("")
        self.title.setFont(font(20, QFont.DemiBold))
        self.title.setWordWrap(True)
        self.title.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.author = QLabel("")
        self.author.setFont(font(13, QFont.DemiBold))
        self.author.setWordWrap(True)
        self.facts = QLabel("")
        self.facts.setProperty("dim", True)
        self.facts.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.bar.setAccessibleName("How much has been heard")
        self.where = QLabel("")
        self.where.setProperty("dim", True)
        for w in (self.title, self.author, self.facts):
            words.addWidget(w)
        words.addSpacing(6)
        words.addWidget(self.bar)
        words.addWidget(self.where)
        go = QHBoxLayout()
        self.btn_go = QPushButton("Go on")
        self.btn_go.setProperty("accent", True)
        self.btn_go.clicked.connect(self.go_on)
        self.btn_over = QPushButton("Start over")
        self.btn_over.clicked.connect(lambda: self.book and self.bp.play(self.book, over=True))
        self.speed = QComboBox()
        self.speed.setAccessibleName("Speed of this book")
        self.speed.setToolTip("Each book keeps its own speed; music plays at its own again after it")
        for v in books.SPEEDS:
            self.speed.addItem(f"{v:g}x", v)
        self.speed.activated.connect(lambda _i: self.book and self.bp.set_speed(self.speed.currentData(), self.book))
        go.addWidget(self.btn_go)
        go.addWidget(self.btn_over)
        go.addSpacing(10)
        go.addWidget(QLabel("Speed"))
        go.addWidget(self.speed)
        go.addStretch(1)
        words.addLayout(go)
        words.addStretch(1)
        about.addLayout(words, 1)
        r.addLayout(about)

        now = QHBoxLayout()
        self.btn_back = QPushButton("−30 s")
        self.btn_back.setAccessibleName("Back 30 seconds")
        self.btn_back.clicked.connect(lambda: self.bp.skip(-30))
        self.btn_pause = QPushButton("Pause")
        self.btn_pause.clicked.connect(self.page.player.toggle)
        self.btn_fwd = QPushButton("+30 s")
        self.btn_fwd.setAccessibleName("Forward 30 seconds")
        self.btn_fwd.clicked.connect(lambda: self.bp.skip(30))
        self.sleep = QComboBox()
        self.sleep.setAccessibleName("Sleep timer")
        for v, t in SLEEP:
            self.sleep.addItem(t, v)
        self.sleep.activated.connect(lambda _i: self.page.set_sleep(self.sleep.currentData()))
        self.now = QLabel("")
        self.now.setProperty("dim", True)
        for w in (self.btn_back, self.btn_pause, self.btn_fwd):
            now.addWidget(w)
        now.addSpacing(10)
        now.addWidget(self.sleep)
        now.addSpacing(10)
        now.addWidget(self.now, 1)
        r.addLayout(now)

        self.parts_head = QLabel("Chapters")
        self.parts_head.setFont(font(13, QFont.DemiBold))
        r.addWidget(self.parts_head)
        self.parts = QListWidget()
        self.parts.setAccessibleName("Chapters")
        self.parts.setSelectionMode(QAbstractItemView.SingleSelection)
        self.parts.itemActivated.connect(self._play_part)
        r.addWidget(self.parts, 1)
        foot = QHBoxLayout()
        self.btn_done = QPushButton("Mark as finished")
        self.btn_done.clicked.connect(self._toggle_done)
        self.btn_folder = QPushButton("Open its folder")
        self.btn_folder.clicked.connect(self._open_folder)
        self.btn_music = QPushButton("Not an audiobook")
        self.btn_music.setToolTip("Its folder goes back among the songs, and stays there")
        self.btn_music.clicked.connect(self._not_a_book)
        foot.addWidget(self.btn_done)
        foot.addWidget(self.btn_folder)
        foot.addStretch(1)
        foot.addWidget(self.btn_music)
        r.addLayout(foot)
        split.addWidget(right)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        split.setSizes([360, 600])
        self.body = split
        lay.addWidget(split, 1)
        lay.addWidget(self.empty, 1)

        self._cover.connect(self._on_cover)
        self._chapters.connect(self._on_chapters)
        self.bp.changed.connect(self._soon)
        pl = page.player
        pl.stateChanged.connect(self._playing)
        pl.songChanged.connect(self._playing)
        pl.positionChanged.connect(lambda _t: self._now_text())
        page.sleep.changed.connect(self._sleep_shown)
        pl.settingsChanged.connect(lambda k: self._sleep_shown() if k == "stop_after" else None)
        self._later = QTimer(self, singleShot=True, interval=700, timeout=self.refresh)
        access.make_keyboard(self)
        self.refresh()
        self._playing()
        self._sleep_shown()

    # ------------------------------------------------------------------ the books
    def refresh(self):
        try:
            self.all = self.lib.book_list()
        except sqlite3.Error:
            self.all = []
        self._fill()

    def _soon(self):
        if self.isVisible() and not self._later.isActive():
            self._later.start()

    def _shown(self) -> list[books.Book]:
        kind = self.show_kind.currentData()
        self.qs.setValue("books/show", kind)
        words = tags.fold(self.search.text()).split()
        out = []
        for b in self.all:
            begun = bool(b.place) and b.heard() >= 1
            if kind == "on" and (b.done or not begun) or kind == "new" and (b.done or begun) or kind == "done" and not b.done:
                continue
            hay = tags.fold(" ".join((b.title, b.author, b.reader)))
            if all(w in hay for w in words):
                out.append(b)
        return out

    def _fill(self):
        key = self.book.key if self.book else (self.bp.key or "")
        shown = self._shown()
        self.list.blockSignals(True)
        self.list.clear()
        pick = 0
        for i, b in enumerate(shown):
            it = QListWidgetItem(f"{b.title}\n{b.author or 'Unknown author'} · {_left(b)}")
            it.setData(Qt.UserRole, b.key)
            it.setIcon(self._icon(b, SMALL))
            it.setSizeHint(QSize(0, SMALL + 10))
            self.list.addItem(it)
            if b.key == key:
                pick = i
        self.list.blockSignals(False)
        n = len(self.all)
        self.info.setText(count(n, "book") if n else "")
        self.body.setVisible(bool(n))
        self.empty.setVisible(not n)
        if shown:
            self.list.setCurrentRow(pick)
        self._chosen()

    def _icon(self, b: books.Book, size: int) -> QIcon:
        return QIcon(self._picture(b, size))

    def _picture(self, b: books.Book, size: int) -> QPixmap:
        img = self._covers.get(b.key)
        if img is None and b.key not in self._asked and b.parts:
            self._asked.add(b.key)
            first = b.parts[0].path
            threading.Thread(target=self._find_cover, args=(b.key, first), daemon=True).start()
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        if img is not None and not img.isNull():
            s = img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            p.drawImage((size - s.width()) // 2, (size - s.height()) // 2, s)
        else:                                   # no picture: the first letter, on a quiet tile
            p.setBrush(QColor(theme.PANEL_2))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(0, 0, size, size, 6, 6)
            p.setPen(QColor(theme.TEXT_DIM))
            p.setFont(font(size * .42, QFont.DemiBold))
            p.drawText(pm.rect(), Qt.AlignCenter, (b.title[:1] or "?").upper())
        p.end()
        return pm

    def _find_cover(self, key: str, path: str):
        data = None
        try:
            data = tags.picture(path)
            if not data:
                pic = tags.folder_picture(os.path.dirname(path))
                if pic and os.path.getsize(pic) <= tags.MAX_PICTURE:
                    with open(pic, "rb") as f:
                        data = f.read()
        except Exception:
            data = None
        img = QImage.fromData(data) if data else QImage()
        if not img.isNull():
            img = img.scaled(BIG * 2, BIG * 2, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        try:
            self._cover.emit(key, img)
        except RuntimeError:
            pass

    def _on_cover(self, key: str, img: QImage):
        if img.isNull():
            return
        self._covers[key] = img
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(Qt.UserRole) == key:
                b = self._by_key(key)
                if b is not None:
                    it.setIcon(self._icon(b, SMALL))
        if self.book is not None and self.book.key == key:
            self.cover.setPixmap(self._picture(self.book, BIG))

    def _by_key(self, key: str) -> books.Book | None:
        return next((b for b in self.all if b.key == key), None)

    # ------------------------------------------------------------------ the one chosen
    def _chosen(self):
        it = self.list.currentItem()
        b = self._by_key(it.data(Qt.UserRole)) if it is not None else None
        self.book = b
        for w in (self.btn_go, self.btn_over, self.speed, self.btn_done, self.btn_folder, self.btn_music):
            w.setEnabled(b is not None)
        if b is None:
            self.title.setText("")
            self.author.setText("")
            self.facts.setText("")
            self.where.setText("")
            self.cover.clear()
            self.parts.clear()
            return
        self.title.setText(b.title)
        self.author.setText(b.author or "Unknown author")
        bits = []
        if b.reader:
            bits.append(f"Read by {b.reader}")
        if b.year:
            bits.append(str(b.year))
        bits.append(long_time(b.duration))
        self.facts.setText(" · ".join(bits))
        heard = b.heard()
        self.bar.setValue(int(1000 * heard / b.duration) if b.duration else 0)
        self.where.setText(_left(b))
        self.cover.setPixmap(self._picture(b, BIG))
        self.btn_go.setText("Listen again" if b.done else "Go on" if b.place and heard >= 1 else "Play")
        self.btn_over.setVisible(bool(b.place) and not b.done)
        self.btn_done.setText("Mark as not finished" if b.done else "Mark as finished")
        i = self.speed.findData(b.speed)
        if i < 0:
            self.speed.addItem(f"{b.speed:g}x", b.speed)
            i = self.speed.count() - 1
        self.speed.setCurrentIndex(i)
        self._parts(b)

    def _parts(self, b: books.Book):
        """Its chapters, or its files: the chapters of a long file looked for first, away from the window"""
        need = [p.path for p in b.parts if not p.sub and (len(b.parts) == 1 or p.duration >= 20 * 60) and self.lib.book_chapters(p.path) is None]
        if need and b.key not in self._probing:
            self._probing.add(b.key)
            self.parts.clear()
            self.parts.addItem("Looking for its chapters…")
            threading.Thread(target=self._probe, args=(b.key, need), daemon=True).start()
            return
        if need:
            return
        self.rows = self.lib.book_rows(b)
        chapters = any((r.sub or 0) < 0 for r in self.rows)
        self.parts_head.setText(count(len(self.rows), "chapter") if chapters else count(len(self.rows), "part"))
        self.parts.clear()
        here = self._place_index(b)
        for i, r in enumerate(self.rows):
            it = QListWidgetItem(f"{r.title or os.path.basename(r.path)}\t{clock(r.duration or 0)}")
            if i == here and not b.done:
                f = it.font()
                f.setBold(True)
                it.setFont(f)
                it.setText("▸ " + it.text())
            self.parts.addItem(it)
        if 0 <= here < self.parts.count():
            self.parts.scrollToItem(self.parts.item(here), QAbstractItemView.PositionAtCenter)

    def _place_index(self, b: books.Book) -> int:
        if not b.place:
            return -1
        i, _t = books.resume_at(b.place, self.rows, 0.0)
        return i

    def _probe(self, key: str, need: list[str]):
        probe = paths.ffprobe_exe()
        found = {p: books.chapters(p, probe) for p in need}
        try:
            self._chapters.emit(key, found)
        except RuntimeError:
            pass

    def _on_chapters(self, key: str, found: dict):
        self._probing.discard(key)
        try:
            for p, ch in found.items():
                self.lib.set_book_chapters(p, ch)
        except sqlite3.Error:
            pass
        if self.book is not None and self.book.key == key:
            self._parts(self.book)

    # ------------------------------------------------------------------ doing
    def go_on(self):
        if self.book is not None:
            self.bp.play(self.book)

    def _play_part(self, it: QListWidgetItem):
        i = self.parts.row(it)
        if self.book is not None and 0 <= i < len(self.rows):
            self.bp.play(self.book, i, 0.0)

    def _toggle_done(self):
        if self.book is not None:
            self.bp.mark_done(self.book, not self.book.done)
            self.refresh()

    def _open_folder(self):
        if self.book is not None and self.book.parts:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(self.book.parts[0].path)))

    def _not_a_book(self):
        if self.book is None:
            return
        folders = {os.path.dirname(p.path) for p in self.book.parts}
        self.page.mark_books(folders, False)
        self._later.start()

    def _menu(self, pos):
        it = self.list.itemAt(pos)
        b = self._by_key(it.data(Qt.UserRole)) if it is not None else None
        if b is None:
            return
        m = QMenu(self)
        m.addAction("Listen again" if b.done else "Go on", lambda: self.bp.play(b))
        m.addAction("Start over", lambda: self.bp.play(b, over=True))
        m.addSeparator()
        m.addAction("Mark as not finished" if b.done else "Mark as finished", lambda: (self.bp.mark_done(b, not b.done), self.refresh()))
        m.addAction("Open its folder", self._open_folder)
        m.addSeparator()
        m.addAction("Not an audiobook", self._not_a_book)
        m.exec(self.list.viewport().mapToGlobal(pos))

    # ------------------------------------------------------------------ what's playing
    def _playing(self):
        pl = self.page.player
        on = bool(self.bp.key) and pl.now() is not None
        for w in (self.btn_back, self.btn_pause, self.btn_fwd):
            w.setEnabled(on)
        self.btn_pause.setText("Pause" if pl.playing and not pl.paused else "Play")
        self._now_text()

    def _now_text(self):
        pl = self.page.player
        r = pl.now()
        if not self.bp.key or r is None:
            self.now.setText("")
            return
        b = self._by_key(self.bp.key)
        name = b.title if b else (r.album or "")
        self.now.setText(f"{name}: {r.title} — {clock(pl.pos)} of {clock(r.duration or 0)}")

    def _sleep_shown(self):
        v = -1 if self.page.player.stop_after else self.page.sleep.mode
        i = self.sleep.findData(v)
        self.sleep.setCurrentIndex(max(0, i))
        words = self.page.sleep_words()
        self.sleep.setToolTip(words or "Pauses after a while, the last seconds fading out")

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()

    def closeEvent(self, e):
        self.bp.save()
        super().closeEvent(e)
