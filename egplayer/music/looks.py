"""The three looks of the Music tab: Library, Studio, Stage. They only show; what's chosen and searched for is in `Browse`, so nothing
is lost by going from one to another."""
from __future__ import annotations

import os
import time

from PySide6.QtCore import QObject, QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QButtonGroup, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QPushButton, QScrollArea, QSizePolicy, QSlider, QSplitter, QStackedWidget, QStyle, QStyledItemDelegate, QToolButton,
                               QVBoxLayout, QWidget)

from .. import motion, theme
from . import db
from .covers import drawn
from .details import DetailsPanel
from .flow import SongFlow
from .side import Side, kids_of, tree_of
from .shots import NAMES as SHOTS
from .stage import StageMap, StageScene
from .stagefx import FxLayer, slide
from .ui import (CoverView, Elided, MusicBar, PathView, ScanBar, Welcome, button, clock, context_menu, count, elide, font, long_time)
from .views import AlbumGrid, SongTable, TrackList, copies_word, describe

BY_TEXT = {"genre": "By genre", "folder": "By folder", "energy": "Calm to lively"}
ENERGY_BANDS = ((.3, "Calm"), (.45, "Gentle"), (.6, "Steady"), (.75, "Lively"), (9.0, "Very lively"))
ORDERS = (("added", "Added lately"), ("title", "Title"), ("artist", "Artist"), ("year", "Year"), ("played", "Played lately"), ("random", "Random"))
CHIPS = (("lossless", "Lossless"), ("hires", "Hi-res"), ("favourite", "Favourites"), ("rating at least 4", "Four stars"), ("unplayed", "Never played"), ("lyrics", "With lyrics"))
SECTIONS = (("albums", "Albums"), ("artists", "Artists"), ("songs", "Songs"), ("genres", "Genres"), ("composers", "Composers"), ("works", "Works"),
            ("people", "People"), ("folders", "Folders"))
GROUPS = {"artists": "artist", "genres": "genre", "composers": "composer", "works": "work", "people": "person", "folders": "folder"}   # a list, and one of it
SOUNDS = ("sounds", "Sounds")
WITH_SOUNDS = ("sounds", "folder", "favourites", "held")     # elsewhere, short sounds found on the PC aren't among the songs
BY_ITSELF = (("recent", "Added lately"), ("unplayed", "Never played"), ("often", "Played often"), ("favourites", "Liked songs"), ("duplicates", "Duplicates"),
             ("missing", "Albums missing songs"), ("held", "Played only when chosen"))
SEP = db.SEP
WORDS = (("both", "Songs and albums"), ("songs", "Songs"), ("albums", "Albums"))   # what Studio's search finds
STUDIO_COLUMNS = ["track", "title", "artist", "album", "time", "format", "lufs", "bpm", "key", "rating", "fav"]
LIBRARY_COLUMNS = ["track", "title", "artist", "album", "time", "year", "rating", "fav"]


class Browse(QObject):
    """What's being looked at, the same for all looks."""
    changed = Signal(str)        # "place", "text", "order", "album"

    def __init__(self, qs, lib: db.Library):
        super().__init__()
        self.qs, self.lib = qs, lib
        self.kind = str(qs.value("music/section", "albums"))
        if self.kind not in dict(SECTIONS) and self.kind not in dict(BY_ITSELF) and (self.kind != "sounds" or not lib.sounds()):
            self.kind = "albums"
        self.value: object = ""
        self.text = ""
        self.chips: set[str] = set()
        self.order = str(qs.value("music/order", "added"))
        if self.order not in dict(ORDERS):
            self.order = "added"
        self.album = 0
        self.songs = False           # songs instead of albums, where both can be shown
        self.folder_albums = False   # the same for folders, the other way round
        self.in_album = 0            # the album that's searched: the one that was open when something was typed
        self.picks: dict[str, str] = {"genre": "", "artist": "", "album": ""}   # Studio's columns
        self.back: list[tuple] = []

    def go(self, kind: str, value: object = "", album: int = 0):
        if (kind, value) != (self.kind, self.value):
            self.back = (self.back + [(self.kind, self.value, self.album)])[-30:]
            self.kind, self.value = kind, value
            if kind in dict(SECTIONS) or kind in dict(BY_ITSELF) or kind == "sounds":
                self.qs.setValue("music/section", kind)
            self.album = album
            self.in_album = 0
            self.changed.emit("place")
        elif album and album != self.album:
            self.set_album(album)

    def go_back(self) -> bool:
        if not self.back:
            return False
        self.kind, self.value, self.album = self.back.pop()
        self.in_album = 0
        self.changed.emit("place")
        return True

    def set_text(self, t: str):
        if t != self.text:
            self.text = t
            self.in_album = self.album if t.strip() or self.chips else 0
            self.changed.emit("text")

    def set_chip(self, key: str, on: bool):
        (self.chips.add if on else self.chips.discard)(key)
        self.in_album = self.album if self.text.strip() or self.chips else 0
        self.changed.emit("text")

    def scope(self) -> str:
        """What a search looks through, in words."""
        if self.album:
            r = self.lib.db.execute("SELECT title FROM albums WHERE id=?", (self.album,)).fetchone()
            if r:
                return str(r[0])
        return "" if self.kind in ("albums", "songs") else self.title()

    def set_order(self, o: str):
        self.order = o
        self.qs.setValue("music/order", o)
        self.changed.emit("order")

    def set_album(self, a: int):
        if a != self.album:
            self.album = a
            if self.in_album:
                self.in_album = a
            self.changed.emit("album")

    def title(self) -> str:
        if self.kind == "playlist":
            return next((n for i, n, _ in self.lib.playlists() if i == self.value), "Playlist")
        if self.kind == "folder":
            return str(self.value).rstrip("\\").rpartition("\\")[2] or str(self.value)
        if self.kind == "work":
            return str(self.value).partition(SEP)[0]
        return str(self.value) if self.value and self.kind not in ("album",) else {**dict(SECTIONS), **dict(BY_ITSELF), **dict([SOUNDS])}.get(self.kind, "Albums")

    def where(self, songs: bool = True, album: bool = True, text: bool = True, words: str = "songs") -> tuple[str, list, str]:
        """(SQL, values, what's wrong with the text). Words that don't make a filter are searched for, only in the folder, album or
        section that's chosen. songs: False for albums, which never have short sounds in them. album: whether an open one counts.
        words: what a plain word finds (db.word_clause): Studio's search finds albums by their names too."""
        parts, args, wrong = [], [], ""
        v = self.value
        rule = next((r for i, _, r in self.lib.playlists() if i == v), "") if self.kind == "playlist" else ""
        if songs and self.kind == "sounds":
            parts.append("s.sound = 1")
        elif songs and self.kind not in WITH_SOUNDS and (self.kind != "playlist" or rule) and self.lib.sounds():
            parts.append(db.MUSIC)
        if self.kind == "artist":
            parts.append("EXISTS (SELECT 1 FROM song_artists x WHERE x.song_id = s.id AND x.key = ?)")
            args.append(db.fold(str(v)))
        elif self.kind == "genre":
            parts.append("EXISTS (SELECT 1 FROM song_genres g WHERE g.song_id = s.id AND g.key = ?)")
            args.append(db.fold(str(v)))
        elif self.kind == "composer":
            parts.append("s.composer = ? COLLATE NOCASE")
            args.append(str(v))
        elif self.kind == "work":
            work, _, composer = str(v).partition(SEP)
            parts.append("s.work = ? COLLATE NOCASE AND s.composer = ? COLLATE NOCASE")
            args += [work, composer]
        elif self.kind == "person":     # whatever they did: played, wrote, sang, conducted, produced
            parts.append("(EXISTS (SELECT 1 FROM credits c WHERE c.song_id = s.id AND c.key = ?) OR EXISTS (SELECT 1 FROM song_artists x WHERE x.song_id = s.id AND x.key = ?))")
            args += [db.fold(str(v))] * 2
        elif self.kind == "duplicates":
            parts.append(db.DUPLICATES)
        elif self.kind == "missing":
            parts.append(db.MISSING)
        elif self.kind == "folder":
            w, a = self.lib.folder_where(str(v))  # with what's in it, and the alike folders beside it that it stands for
            parts.append(w)
            args += a
        elif self.kind == "favourites":
            parts.append("s.fav = 1")
        elif self.kind == "held":
            parts.append(db.IS_HELD)
        elif self.kind == "unplayed":
            parts.append("s.plays = 0")
        elif self.kind == "often":
            parts.append("s.plays > 1")
        elif self.kind == "playlist":
            if rule:
                try:
                    sql, a = db.compile_filter(db.rule_text(rule)[0])
                    if sql:
                        parts.append(f"({sql})")
                        args += a
                except db.FilterError:
                    pass
            else:
                parts.append("s.id IN (SELECT s2.id FROM playlist_songs p JOIN songs s2 ON s2.path = p.path AND s2.sub = p.sub WHERE p.playlist_id = ?)")
                args.append(v)
        if album and self.in_album:
            if not songs:
                text = False
            else:
                w, a = db.album_where(self.in_album)
                parts.append(w)
                args += a
        for c in sorted(self.chips) if text else ():
            sql, a = db.compile_filter(c)
            parts.append(f"({sql})")
            args += a
        if text and self.text.strip():
            try:
                sql, a = db.compile_filter(self.text, words)
            except db.FilterError as e:
                wrong = str(e)
                sql, a = db.plain_words(self.text, words)
            if sql:
                parts.append(f"({sql})")
                args += a
        return " AND ".join(parts), args, wrong

    def song_order(self) -> str:
        if self.kind == "recent":
            return db.ORDERS["added"]
        if self.kind == "often":
            return db.ORDERS["plays"]
        if self.kind == "work":
            return db.WORK_ORDER
        if self.kind == "duplicates":
            return "s.artist_key, s.title_key, s.lossless DESC, s.bitrate DESC, s.path"
        if self.kind in ("artist", "composer", "folder", "favourites", "person"):
            return "s.folder COLLATE NOCASE, s.disc, s.track, s.title_key" if self.kind == "folder" else db.ORDERS["artist"]
        if self.kind == "playlist":
            rule = next((r for i, _, r in self.lib.playlists() if i == self.value), "")
            return db.ORDERS.get(db.rule_text(rule)[1], "") if rule else ""
        if self.kind == "sounds":
            return "s.folder COLLATE NOCASE, s.title_key"
        return db.ORDERS["artist"] if self.kind != "songs" else db.ORDERS["title"]

    def fill(self, model, words: str = "songs"):
        """Puts the songs into a table. A 1:1 copy of a song is shown once, the others under it (db.Library.one_each), but not
        among the duplicates, and not in a playlist made by hand, whose places are its own."""
        where, args, _ = self.where(words=words)
        model.fold = self.kind != "duplicates"
        if self.kind == "playlist":
            rule = next((r for i, _, r in self.lib.playlists() if i == self.value), "")
            if not rule:
                ids = self.lib.playlist_ids(self.value)
                if self.text.strip() or self.chips:
                    ok = set(self.lib.ids(where, args))
                    ids = [i for i in ids if i in ok]
                model.fold = False
                model.load_ids(ids)
                return
            limit = db.rule_text(rule)[2]
            if limit:
                model.load_ids(self.lib.ids(where, args, self.song_order())[:limit])
                return
        if self.kind in ("recent", "often"):
            model.load_ids(self.lib.ids(where, args, self.song_order())[:500])
            return
        model.load(where, args, self.song_order())


# ---------------------------------------------------------------------- pieces
class RowDelegate(QStyledItemDelegate):
    """A line with a name at the left and a number at the right."""

    def __init__(self, parent, h: int = 28):
        super().__init__(parent)
        self.h = h

    def sizeHint(self, o, ix):
        return QSize(60, self.h if ix.data(Qt.UserRole + 2) != "head" else 30)

    def paint(self, p, o, ix):
        head = ix.data(Qt.UserRole + 2) == "head"
        r = o.rect
        sel = bool(o.state & QStyle.State_Selected)
        p.setRenderHint(QPainter.Antialiasing)
        if sel or o.state & QStyle.State_MouseOver and not head:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.SELECT if sel else theme.HOVER))
            p.drawRoundedRect(r.adjusted(2, 0, -2, -1), 3, 3)
        f = font(11 if head else 13)
        p.setFont(f)
        p.setPen(QColor(theme.TEXT_DIM if head else theme.SELECT_TEXT if sel else theme.TEXT))
        n = str(ix.data(Qt.UserRole + 1) or "")
        w = r.width() - 24
        if n:
            nf = font(12)
            p.setFont(nf)
            p.setPen(QColor(theme.SELECT_TEXT if sel else theme.TEXT_DIM))
            p.drawText(r.adjusted(12, 0, -12, 0), int(Qt.AlignRight | Qt.AlignVCenter), n)
            w -= 12 + 8 * len(n)
            p.setFont(f)
            p.setPen(QColor(theme.SELECT_TEXT if sel else theme.TEXT))
        p.drawText(r.adjusted(12, 6 if head else 0, -12, 0), int(Qt.AlignLeft | Qt.AlignVCenter), elide(str(ix.data() or ""), f, w))


class Lines(QListWidget):
    def __init__(self, name: str, h: int = 28):
        super().__init__()
        self.setAccessibleName(name)
        self.setItemDelegate(RowDelegate(self, h))
        self.setFrameShape(QListWidget.NoFrame)
        self.setMouseTracking(True)
        self.setUniformItemSizes(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setStyleSheet("QListWidget { background: transparent; border: 0; outline: 0; }")

    def add(self, text, n="", data=None, head=False) -> QListWidgetItem:
        it = QListWidgetItem(text)
        it.setData(Qt.UserRole, data)
        it.setData(Qt.UserRole + 1, f"{n:,}" if isinstance(n, int) else n)
        if head:
            it.setData(Qt.UserRole + 2, "head")
            it.setFlags(Qt.NoItemFlags)
        self.addItem(it)
        return it


class SearchBox(QLineEdit):
    """Types into Browse after a moment; the same text in every look. Says what's searched: the folder or album that's chosen."""

    def __init__(self, browse: Browse, hint: str, inside: str):
        """inside: as the hint, for one place; {} is its name"""
        super().__init__()
        self.browse, self.hint, self.inside = browse, hint, inside
        self._scope()
        self.setClearButtonEnabled(True)
        self.setAccessibleName("Search music")
        self._wait = QTimer(self, singleShot=True, interval=160, timeout=lambda: browse.set_text(self.text()))
        self.textEdited.connect(lambda _t: self._wait.start())
        self.returnPressed.connect(lambda: (self._wait.stop(), browse.set_text(self.text())))
        browse.changed.connect(self._changed)
        self.setText(browse.text)

    def _changed(self, what):
        if what == "text" and self.text() != self.browse.text and not self._wait.isActive():
            self.setText(self.browse.text)
        if what in ("place", "album"):
            self._scope()

    def _scope(self):
        s = self.browse.scope()
        if len(s) > 40:
            s = s[:38] + "…"
        self.setPlaceholderText(self.inside.format(s) if s else self.hint)
        self.setToolTip(f"Only {s} is searched" if s else "")

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape and self.text():
            self.clear()
            self.browse.set_text("")
        else:
            super().keyPressEvent(e)


class AlbumPanel(QFrame):
    """An album, opened in the grid."""

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.album: tuple | None = None
        self.rows: list = []
        self.setObjectName("albumPanel")
        theme.styled(self, lambda: f"QFrame#albumPanel {{ background: {theme.PANEL}; border: 1px solid {theme.BORDER}; border-radius: 6px; }}")
        self.title = Elided("", 19, QFont.DemiBold)
        self.info = Elided("", 13, QFont.Normal, "TEXT_DIM")
        self.more = Elided("", 13, QFont.Normal, "TEXT_DIM")
        self.gone = Elided("", 13, QFont.Normal, "WARN")
        self.gone.hide()
        self.play = QPushButton("Play")
        self.play.setProperty("accent", True)
        self.play.setFixedHeight(36)
        self.play.setMinimumWidth(84)
        self.play.clicked.connect(lambda: self.rows and page.play(self.rows, 0))
        self.shuf = button("shuffle", "Play in random order", 36, 15)
        self.shuf.clicked.connect(lambda: self.rows and page.play_shuffled(self.rows))
        self.add = button("add", "Add to the queue", 36, 14)
        self.add.clicked.connect(lambda: page.player.add(self.rows))
        self.dots = button("more", "More", 36, 15)
        self.dots.clicked.connect(lambda: context_menu(page, self.rows, self, self.dots.mapToGlobal(QPoint(0, 38))))
        left = QVBoxLayout()
        left.setSpacing(3)
        left.addWidget(self.title)
        left.addWidget(self.info)
        left.addWidget(self.more)
        left.addWidget(self.gone)
        left.addSpacing(8)
        b = QHBoxLayout()
        b.setSpacing(6)
        for x in (self.play, self.shuf, self.add, self.dots):
            b.addWidget(x)
        b.addStretch(1)
        left.addLayout(b)
        left.addStretch(1)
        self.leftw = QWidget()
        left.setContentsMargins(0, 0, 0, 0)
        self.leftw.setLayout(left)
        self.tracks = TrackList(page, 2)
        self.tracks.grew = self._grew
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(18, 14, 14, 12)
        self.lay.setSpacing(22)
        self.leftw.setFixedWidth(240)
        self.lay.addWidget(self.leftw, 0, Qt.AlignTop)
        self.lay.addWidget(self.tracks, 1, Qt.AlignTop)

    def set(self, album: tuple, rows: list, of: int = 0):
        """of: how many it has, if only some are shown"""
        self.album, self.rows = album, rows
        self.title.setText(album[1])
        self.info.setText(describe(album))
        f = {r.format for r in rows}
        lib = self.page.lib
        once = lib.one_each_rows(rows)                     # a song here twice 1:1 counts once, as it's listed
        extra = len(rows) - len(once)
        if of:
            of = len(lib.one_each_rows(lib.album_songs(album[0])))
        self.more.setText(", ".join(x for x in (f"{len(once)} of {count(of, 'song')}" if of else count(len(once), "song"),
                                                  copies_word(extra) if extra else "", long_time(sum(r.duration or 0 for r in once)),
                                                  next(iter(f)) if len(f) == 1 else "") if x))
        gone = self.page.lib.missing(album[0]) if album[0] and album[0] > 0 else []
        discs = len({d for _, d, _ in gone}) > 1 or any(d > 1 for _, d, _ in gone)
        text = "; ".join(" ".join(x for x in (name, f"disc {d}:" if discs else "", ", ".join(map(str, ns[:12])) + ("…" if len(ns) > 12 else "")) if x)
                         for name, d, ns in gone)
        self.gone.setText(f"Missing: {text}" if gone else "")
        self.gone.setToolTip("Not in the library, as the songs' numbers tell" if gone else "")
        self.gone.setVisible(bool(gone))
        self.tracks.set(rows)

    def _grew(self):
        """Copies opened or closed in the list: the grid makes room"""
        v = self.parentWidget()
        grid = v.parentWidget() if v is not None else None
        if grid is not None and hasattr(grid, "_geometry"):
            grid._geometry()
            grid.viewport().update()

    def heightForWidth(self, w: int) -> int:
        tw = max(120, w - 240 - 18 - 14 - 22)
        shown = len(self.tracks.rows)       # copies of one song are one line, until they're opened
        n = max(1, min(self.tracks.most, tw // 250, (shown + 2) // 3))
        return max(150, (shown + n - 1) // n * self.tracks.rh) + 28


class MiniQueue(QListWidget):
    """What's next: drag to move, Delete to remove, double-click to play."""

    def __init__(self, page, clear: bool = False):
        super().__init__()
        self.page, self.clear = page, clear
        self.setAccessibleName("Queue")
        self.setFrameShape(QListWidget.NoFrame)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setItemDelegate(QueueDelegate(page, self))
        self.setStyleSheet("QListWidget { background: transparent; border: 0; outline: 0; }")
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.itemDoubleClicked.connect(lambda it: page.player.play_at(self.row(it)))
        self.model().rowsMoved.connect(self._moved)
        page.player.queueChanged.connect(self.later)
        page.player.songChanged.connect(self.later)
        page.player.stateChanged.connect(self.viewport().update)
        page.covers.ready.connect(lambda _n: self.isVisible() and self.viewport().update())
        self._busy = False
        self._old = True
        self._soon = QTimer(self, singleShot=True, interval=30, timeout=self.refresh)

    def later(self):
        self._old = True
        if self.isVisible():
            self._soon.start()

    def showEvent(self, e):
        super().showEvent(e)
        if self._old:
            self.refresh()
        self.center()

    def refresh(self):
        items = self.page.player.queue.items
        self._old = False
        self._busy = True
        if self.count() != len(items):
            v = self.verticalScrollBar().value()
            self.clear_all(len(items))
            self.verticalScrollBar().setValue(v)
        for i, r in enumerate(items[:4000]):
            it = self.item(i)
            if it.data(Qt.UserRole) is not r:
                it.setData(Qt.UserRole, r)
                it.setText(f"{r.title}, {r.artist}")
        self._busy = False
        self.viewport().update()
        if self._shown != self.page.player.queue.at:
            self._shown = self.page.player.queue.at
            self.center()

    _shown = -2

    def clear_all(self, n):
        self.setUpdatesEnabled(False)
        while self.count() > min(n, 4000):
            self.takeItem(self.count() - 1)
        while self.count() < min(n, 4000):
            self.addItem(QListWidgetItem(""))
        self.setUpdatesEnabled(True)

    def center(self):
        it = self.item(self.page.player.queue.at) if self.page.player.queue.at >= 0 else None
        if it is not None:
            self.scrollToItem(it, QAbstractItemView.PositionAtCenter if self.page.player.queue.at > 3 else QAbstractItemView.EnsureVisible)

    def _moved(self, _p, start, end, _d, row):
        if not self._busy:
            b = row if row < start else row - 1
            self._old = True
            if start == end:
                self.page.player.move(start, b)
            else:
                self.page.player.queueChanged.emit()

    def picked(self) -> list[int]:
        return sorted(self.row(i) for i in self.selectedItems())

    def _menu(self, at):
        rows = [self.page.player.queue.items[i] for i in self.picked() if i < len(self.page.player.queue.items)]
        if rows:
            context_menu(self.page, rows, self, self.viewport().mapToGlobal(at), lambda m: m.addAction("Remove from the queue", lambda: self.page.player.remove(self.picked())))

    def keyPressEvent(self, e):
        places = self.picked()
        if e.key() == Qt.Key_Delete and places:
            self.page.player.remove(places)
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter) and places:
            self.page.player.play_at(places[0])
        elif e.modifiers() & Qt.AltModifier and e.key() in (Qt.Key_Up, Qt.Key_Down) and len(places) == 1:
            b = places[0] + (-1 if e.key() == Qt.Key_Up else 1)
            if 0 <= b < len(self.page.player.queue.items):
                self.page.player.move(places[0], b)
                self.refresh()
                self.setCurrentRow(b)
        else:
            super().keyPressEvent(e)


class QueueDelegate(QStyledItemDelegate):
    def __init__(self, page, view):
        super().__init__(view)
        self.page, self.view = page, view
        self._drawn: dict = {}

    def sizeHint(self, o, ix):
        return QSize(120, 50)

    def paint(self, p, o, ix):
        r = ix.data(Qt.UserRole)
        if r is None:
            return
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        q = self.page.player.queue
        on = ix.row() == q.at
        past = ix.row() < q.at
        tint = 255 if self.view.clear or theme.dark() else 0
        if on:
            bg = QColor(theme.SELECT)
        elif o.state & QStyle.State_Selected:
            bg = QColor(tint, tint, tint, 34 if tint else 20)
        elif o.state & QStyle.State_MouseOver:
            bg = QColor(tint, tint, tint, 14 if tint else 10)
        else:
            bg = None
        if bg is not None:
            p.setPen(Qt.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(o.rect.adjusted(4, 0, -4, -1), 4, 4)
        p.setOpacity(.55 if past else 1.0)
        box = o.rect.adjusted(12, 6, 0, 0)
        box.setSize(QSize(38, 38))
        pm = self.page.covers.get(r.cover, 360)
        if pm is None:
            k = (r.album or r.title, r.artist)
            pm = self._drawn.get(k)
            if pm is None:
                if len(self._drawn) > 200:
                    self._drawn.clear()
                pm = self._drawn[k] = drawn(k[0], k[1], 80)
        p.drawPixmap(box, pm)
        t = clock(r.duration)
        mono = font(12, mono=True)
        p.setFont(mono)
        c = QColor(theme.SELECT_TEXT if on else theme.TEXT)
        dim = QColor(theme.SELECT_TEXT if on else "#b4b8ca" if self.view.clear else theme.TEXT_DIM)
        p.setPen(dim)
        right = o.rect.adjusted(0, 0, -16, 0)
        p.drawText(right, int(Qt.AlignRight | Qt.AlignVCenter), t)
        x, w = box.right() + 12, o.rect.right() - box.right() - 12 - 16 - 9 * len(t) - 6
        f = font(13, QFont.DemiBold if on else QFont.Normal)
        p.setFont(f)
        p.setPen(c)
        p.drawText(x, o.rect.top() + 6, w, 20, int(Qt.AlignVCenter), elide(r.title, f, w))
        f = font(12)
        p.setFont(f)
        p.setPen(dim)
        p.drawText(x, o.rect.top() + 25, w, 18, int(Qt.AlignVCenter), elide(r.artist, f, w))
        p.setOpacity(1.0)


# ---------------------------------------------------------------------- Library
class LibraryLook(QWidget):
    def __init__(self, page):
        super().__init__()
        self.page, self.b = page, page.browse
        self.side = Side()
        self.side.chosen.connect(self._on_side)
        self.side.customContextMenuRequested.connect(self._side_menu)
        add, self.pc, where, new = QPushButton("Add folder…"), QPushButton("Scan this PC"), QPushButton("Locations…"), QPushButton("New playlist…")
        add.clicked.connect(page.add_folder)
        self.pc.setToolTip("Look for every sound on every internal and USB drive")
        self.pc.clicked.connect(page.scan_pc)
        where.setToolTip("Which folders are looked in")
        where.clicked.connect(page.edit_folders)
        new.clicked.connect(lambda: page.new_playlist([]))
        s = QWidget()
        s.setObjectName("browserSide")
        sl = QVBoxLayout(s)
        sl.setContentsMargins(6, 8, 7, 10)
        sl.setSpacing(6)
        sl.addWidget(self.side, 1)
        for x in (new, add, self.pc, where):
            sl.addWidget(x)
        s.setMinimumWidth(170)
        s.setMaximumWidth(520)
        # ---- the head
        self.backb = button("back", "Back (Alt+←)", 30, 13)
        self.backb.clicked.connect(self.b.go_back)
        self.title = QLabel("Albums")
        self.title.setObjectName("browserTitle")
        self.n = QLabel("")
        self.n.setProperty("dim", True)
        self.search = SearchBox(self.b, "Search all music (Ctrl+F)", "Search in {} (Ctrl+F)")
        self.search.setMinimumWidth(150)
        self.search.setMaximumWidth(290)
        self.search.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.order = QComboBox()
        for k, t in ORDERS:
            self.order.addItem(t, k)
        self.order.setAccessibleName("Order")
        self.order.activated.connect(lambda i: self.b.set_order(self.order.itemData(i)))
        self.kind = QToolButton()
        self.kind.setCheckable(True)
        self.kind.setText("Songs")
        self.kind.setToolTip("Show the songs instead of the albums")
        self.kind.clicked.connect(self._on_kind)
        self.sizes = QSlider(Qt.Horizontal)
        self.sizes.setRange(90, 300)
        self.sizes.setFixedWidth(80)
        self.sizes.setAccessibleName("Cover size")
        self.shuffle = QPushButton("Shuffle all")
        self.shuffle.clicked.connect(self._shuffle)
        head = QHBoxLayout()
        head.setContentsMargins(20, 10, 20, 0)
        head.setSpacing(9)
        for w in (self.backb, self.title, self.n):
            head.addWidget(w)
        head.addStretch(1)
        for w in (self.search, self.order, self.kind, self.sizes, self.shuffle):
            head.addWidget(w, 2 if w is self.search else 0)
        self.chips = QHBoxLayout()
        self.chips.setContentsMargins(20, 0, 20, 0)
        self.chips.setSpacing(7)
        self.chip_buttons = {}
        for k, t in CHIPS:
            c = QToolButton()
            c.setText(t)
            c.setCheckable(True)
            c.setCursor(Qt.PointingHandCursor)
            theme.styled(c, lambda: f"QToolButton {{ border: 1px solid {theme.BORDER}; border-radius: 14px; padding: 4px 12px; background: {theme.PANEL}; color: {theme.TEXT}; }}"
                            f"QToolButton:hover {{ background: {theme.HOVER}; }} QToolButton:checked {{ background: {theme.SELECT}; color: {theme.SELECT_TEXT}; border-color: {theme.ACCENT}; }}"
                            f"QToolButton:focus {{ border-color: {theme.FOCUS}; }}")
            c.clicked.connect(lambda on, k=k: self.b.set_chip(k, on))
            self.chip_buttons[k] = c
            self.chips.addWidget(c)
        self.wrong = Elided("", 12, QFont.Normal, "TEXT_DIM")
        self.chips.addWidget(self.wrong, 1)
        # ---- what's shown
        self.grid = AlbumGrid(page)
        self.panel = AlbumPanel(page)
        self.grid.set_panel(self.panel)
        self.grid.chosen.connect(self._on_album)
        self.grid.played.connect(page.play_album)
        self.grid.menuWanted.connect(lambda a, at: context_menu(page, page.lib.album_songs(a), self, at))
        self.sizes.setValue(self.grid.cover)
        self.sizes.valueChanged.connect(self.grid.set_cover)
        self.table = SongTable(page, LIBRARY_COLUMNS, "library")
        self.table.extra = self._table_extra
        self.groups = Lines("List", 34)
        self.groups.setStyleSheet("QListWidget { background: transparent; border: 0; outline: 0; padding: 0 14px; }")
        self.groups.itemActivated.connect(self._on_group)
        self.groups.itemClicked.connect(self._on_group)
        self.none = QLabel("")
        self.none.setAlignment(Qt.AlignCenter)
        self.none.setWordWrap(True)
        self.none.setFont(font(14))
        self.none.setProperty("dim", True)
        self.welcome = Welcome(page)
        self.stack = motion.pages(QStackedWidget(), 8)
        for w in (self.grid, self.table, self.groups, self.none, self.welcome):
            self.stack.addWidget(w)
        self.scanbar = ScanBar(page)
        main = QWidget()
        ml = QVBoxLayout(main)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(10)
        ml.addLayout(head)
        ml.addLayout(self.chips)
        ml.addWidget(self.stack, 1)
        ml.addWidget(self.scanbar)
        self.split = QSplitter(Qt.Horizontal)
        self.split.addWidget(s)
        self.split.addWidget(main)
        self.split.setStretchFactor(0, 0)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([230, 1000])
        self.split.setCollapsible(1, False)
        self.split.setHandleWidth(1)
        self.bar = MusicBar(page, "library")
        o = QVBoxLayout(self)
        o.setContentsMargins(0, 0, 0, 0)
        o.setSpacing(0)
        o.addWidget(self.split, 1)
        o.addWidget(self.bar)
        self.b.changed.connect(self._changed)
        self._stale = True

    def resizeEvent(self, e):
        super().resizeEvent(e)
        w = self.width()
        for x, need in ((self.sizes, 980), (self.order, 860), (self.shuffle, 780)):
            x.setVisible(w >= need and (x is not self.sizes or self.stack.currentWidget() is self.grid))
        for i, c in enumerate(self.chip_buttons.values()):
            c.setVisible(w >= 520 + i * 95)

    # ---- the sections
    def fill_side(self):
        lib = self.page.lib
        s, a, _ = lib.counts()
        has = {"works": "SELECT EXISTS(SELECT 1 FROM songs WHERE work <> '' AND sound = 0)", "people": "SELECT EXISTS(SELECT 1 FROM credits)"}
        tips = {"works": "Classical music: each work, by its composer, with its movements in order",
                "people": "Everyone the songs name: who played, sang, wrote, conducted, produced"}
        rows = [((k, ""), t, a if k == "albums" else s if k == "songs" else "", tips.get(k, "")) for k, t in SECTIONS
                if k != "folders" and (k not in has or self.b.kind == k or lib.db.execute(has[k]).fetchone()[0])]
        n = lib.sounds()
        if n or self.b.kind == "sounds":
            rows.append(((SOUNDS[0], ""), SOUNDS[1], n, "Found on this PC, without an album: what belongs to a program or game and names no artist.\nThose in folders you add yourself are among the songs. " + db.short_rule(lib.least)))
        self.pc.setText("Rescan this PC" if self.page.whole_pc else "Scan this PC")
        lists = [(("playlist", pid), name, "", "Fills itself: " + db.rule_text(rule)[0] if rule else "") for pid, name, rule in lib.playlists()]
        by = [((k, ""), t, "", "") for k, t in BY_ITSELF if k != "held" or self.b.kind == "held" or lib.held()]
        self.side.fill([("", rows), ("BY THEMSELVES", by), ("PLAYLISTS", lists)], lib.folders())

    def _mark(self):
        k = self.b.kind
        self.side.mark((k, self.b.value), ({v: g for g, v in GROUPS.items()}.get(k, k), ""))

    def _on_side(self, kind, value):
        QTimer.singleShot(0, self, lambda: self.b.go(kind, value))  # not now: the tree is still busy with this

    def _side_menu(self, at):
        it = self.side.itemAt(at)
        d = it.data(0, Qt.UserRole) if it is not None else None
        where = self.side.viewport().mapToGlobal(at)
        if d and d[0] == "playlist":
            self.page.playlist_menu(d[1], where)
        elif d and d[0] == "folder":
            self.page.folder_menu(d[1], where)

    def _table_extra(self, m: QMenu):
        if self.b.kind == "playlist" and not next((r for i, _, r in self.page.lib.playlists() if i == self.b.value), ""):
            places = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
            m.addAction("Remove from this playlist", lambda: self.page.remove_from_playlist(self.b.value, places))

    # ---- what's shown
    def _changed(self, what):
        if not self.isVisible():
            self._stale = True
        elif what == "album":
            if not self.grid.open_id(self.b.album) and self.b.album and self.stack.currentWidget() is self.grid:
                pass
        else:
            self.refresh(what)

    def showEvent(self, e):
        super().showEvent(e)
        if self._stale:
            self.refresh("place")

    def refresh(self, what: str = ""):
        self._stale = False
        b, lib = self.b, self.page.lib
        if what in ("", "library") or not self.side.topLevelItemCount() or b.kind == "playlist" and self.side.find(("playlist", b.value)) is None:
            self.fill_side()
        if what in ("", "place", "library"):
            self._mark()
        for k, c in self.chip_buttons.items():
            c.setChecked(k in b.chips)
        self.order.setCurrentIndex(max(0, self.order.findData(b.order)))
        self.title.setText(b.title())
        self.backb.setVisible(bool(b.back))
        where, args, wrong = b.where()
        self.wrong.setText(f"{wrong}: searched as words" if wrong else "")
        group = b.kind in GROUPS
        both = b.kind in ("artist", "genre", "composer", "folder", "person")
        songs = (b.kind in ("songs", "playlist", "recent", "unplayed", "often", "favourites", "sounds", "work", "duplicates", "held")
                 or both and (not b.folder_albums if b.kind == "folder" else b.songs))
        self.kind.setVisible(both)
        self.kind.setText("Albums" if b.kind == "folder" else "Songs")
        self.kind.setToolTip("Show the albums instead of the songs" if b.kind == "folder" else "Show the songs instead of the albums")
        self.kind.setChecked(b.folder_albums if b.kind == "folder" else b.songs)
        if not lib.counts()[0] and not ((songs or b.kind == "folders") and lib.sounds()):
            self.stack.setCurrentWidget(self.welcome)
            self.n.setText("")
        elif group:
            self._fill_groups(where, args)
        elif songs:
            b.fill(self.table.m)
            self.table.unsorted()
            self.stack.setCurrentWidget(self.table if self.table.m.ids else self.none)
            self.n.setText(count(len(self.table.m.ids), "sound" if b.kind == "sounds" else "song") + self._more())
            self.none.setText("Nothing found." if b.text or b.chips else {"duplicates": "No song is here twice.",
                                                                          "held": "Every song can play by itself. Right-click one and choose "
                                                                                  "Never play by itself to keep it for when you choose it.",
                                                                          "favourites": "No liked songs yet. The heart beside a song likes it."}
                              .get(b.kind, "Nothing here."))
        else:
            items = lib.albums("", b.order, *b.where(False)[:2])
            if b.kind == "albums":
                liked = lib.liked(*b.where(False)[:2], b.text)
                if liked is not None:
                    items = [liked] + list(items)
            self.grid.set_items(items, keep=what not in ("place",))
            self.stack.setCurrentWidget(self.grid if items else self.none)
            self.none.setText("Nothing found." if b.text or b.chips else {"missing": "No album is missing a song, as far as their numbers tell."}.get(b.kind, "Nothing found."))
            self.n.setText(count(len(items), "album") + self._more())
            if b.album:
                if not self.grid.open_id(b.album):
                    pass
                elif self.grid.opened >= 0:
                    self._fill_panel(b.album)
        self.shuffle.setEnabled(not group)
        self.sizes.setVisible(self.stack.currentWidget() is self.grid and self.width() >= 980)

    def _more(self) -> str:
        """What someone did, after the number of their songs"""
        b = self.b
        if b.kind != "person":
            return ""
        roles = self.page.lib.roles(str(b.value))
        return "  ·  " + ", ".join(f"{db.role_name(r)} {n}" for r, n in roles[:6]) if roles else ""

    def _fill_groups(self, where, args):
        b, lib = self.b, self.page.lib
        q = db.fold(b.text)
        heads = b.kind == "works"
        rows = {"artists": lambda: [(n, s, n) for n, s, _, _ in lib.artists(b.text)], "genres": lambda: [(n, c, n) for n, c in lib.genres() if all(w in db.fold(n) for w in q.split())],
                "composers": lambda: [(n, c, n) for n, c in lib.composers() if all(w in db.fold(n) for w in q.split())],
                "works": lambda: [(w, n, db.work_value(w, c), c) for w, c, n, _r in lib.works(b.text)],
                "people": lambda: [(f"{n}  —  {', '.join(db.role_name(r) for r in (roles or '').split(','))}", c, n) for n, c, roles in lib.people(b.text)],
                "folders": lambda: [(n, c, n) for n, c in lib.folders() if all(w in db.fold(n) for w in q.split())]}[b.kind]()
        self.groups.setUpdatesEnabled(False)
        self.groups.clear()
        last = None
        for row in rows[:20000]:
            name, n, data = row[:3]
            if heads and row[3] != last:      # works under their composer
                last = row[3]
                self.groups.add((last or "Composer not named").upper(), head=True)
            self.groups.add(name, n, data).setToolTip(name)
        self.groups.setUpdatesEnabled(True)
        self.stack.setCurrentWidget(self.groups if rows else self.none)
        self.none.setText("Nothing found." if b.text else {"works": "No song names its work. The tag editor can (Ctrl+Shift+T).",
                                                          "people": "No song names who played, wrote or produced it."}.get(b.kind, "Nothing found."))
        self.n.setText(f"{len(rows):,}")

    def _on_group(self, it):
        kind = GROUPS.get(self.b.kind)
        d = it.data(Qt.UserRole) if it is not None else None
        if kind and d:
            def go():
                self.b.text = ""
                self.search.clear()
                self.b.go(kind, d)
            QTimer.singleShot(0, self, go)

    def _on_kind(self, on):
        if self.b.kind == "folder":
            self.b.folder_albums = on
        else:
            self.b.songs = on
        self.refresh()

    def _fill_panel(self, a):
        x = next((x for x in self.grid.items if x[0] == a), None)
        if x is not None:
            rows = self.page.lib.album_songs(a)
            if self.b.in_album == a:
                where, args, _ = self.b.where()
                self.panel.set(x, self.page.lib.songs(where, args, db.IN_ALBUM), len(rows))
            else:
                self.panel.set(x, rows)
            self.grid._geometry()

    def _on_album(self, a):
        self.b.set_album(a)
        if a:
            self._fill_panel(a)
        elif (self.b.text.strip() or self.b.chips) and self.grid.isVisible():  # what was searched for in it is now searched for here
            QTimer.singleShot(0, self, lambda: self.refresh("text"))

    def _shuffle(self):
        where, args, _ = self.b.where()
        ids = self.table.m.ids if self.stack.currentWidget() is self.table else self.page.lib.ids(where, args)
        self.page.shuffle_ids(ids, self.b.title())

    def show_song(self, r) -> bool:
        """The song chosen where it's shown: in its album, opened in the grid, or in the list of songs"""
        if self.stack.currentWidget() is self.table:
            return self.table.show_id(r.id)
        if self.grid.opened >= 0 and self.panel.isVisible():
            k = self.panel.tracks.mark(r.id)
            if k >= 0:
                self.panel.tracks.setFocus(Qt.OtherFocusReason)
                return True
        return False


# ---------------------------------------------------------------------- Studio
class FoldHead(QAbstractButton):
    """A panel's head that opens and closes it: a chevron and the name, and while it's closed a few words of what's in it."""

    def __init__(self, title: str, summary=None):
        super().__init__()
        self.setText(title)
        self.setCheckable(True)
        self.summary = summary          # () -> str, shown at the right while it's closed
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_Hover)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.toggled.connect(self._said)
        self._said(False)

    def _said(self, on: bool):
        self.setAccessibleName(f"{self.text()}, {'shown' if on else 'hidden'}")
        self.setToolTip(f"Hide {self.text()[:1].lower()}{self.text()[1:]}" if on else f"Show {self.text()[:1].lower()}{self.text()[1:]}")

    def sizeHint(self):
        return QSize(160, 30)

    def minimumSizeHint(self):
        return QSize(90, 30)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        r = QRectF(self.rect())
        hot = self.underMouse() or self.isDown()
        if hot:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.HOVER))
            p.drawRoundedRect(r.adjusted(2, 2, -2, -2), 4, 4)
        if self.hasFocus():
            p.setPen(QColor(theme.ACCENT))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(1.5, 1.5, -1.5, -1.5), 4, 4)
        on = self.isChecked()
        p.setPen(QColor(theme.TEXT_DIM))
        if theme.icon_families():
            p.setFont(theme.icon_font(10))
            p.drawText(QRectF(8, 0, 16, r.height()), Qt.AlignCenter, theme.ICONS["down" if on else "right"])
        else:
            p.setFont(font(11))
            p.drawText(QRectF(8, 0, 16, r.height()), Qt.AlignCenter, "▾" if on else "▸")
        f = font(12, QFont.DemiBold)
        p.setFont(f)
        p.setPen(QColor(theme.TEXT if hot else theme.TEXT_DIM))
        tw = min(QFontMetricsF(f).horizontalAdvance(self.text()), r.width() - 38)
        p.drawText(QRectF(28, 0, r.width() - 36, r.height()), Qt.AlignLeft | Qt.AlignVCenter, elide(self.text(), f, r.width() - 36))
        words = self.summary() if not on and self.summary is not None else ""
        if words:
            sf = font(11.5)
            p.setFont(sf)
            p.setPen(QColor(theme.TEXT_DIM))
            x = 28 + tw + 14
            if r.width() - x - 10 > 30:
                p.drawText(QRectF(x, 0, r.width() - x - 10, r.height()), Qt.AlignRight | Qt.AlignVCenter, elide(words, sf, r.width() - x - 10))


def panel(title: str, *inside, right: QWidget | None = None, stretch: bool = True, fold: dict | None = None) -> QFrame:
    """A panel with its name at the top. fold: it opens and closes by its head; {"qs", "key": where it's kept, "open": at first,
    "summary": () -> words shown while it's closed, "changed": (on) -> None}"""
    f = QFrame()
    f.setObjectName("studioPanel")
    theme.styled(f, lambda: f"QFrame#studioPanel {{ background: {theme.PANEL}; border: 1px solid {theme.BORDER}; border-radius: 4px; }}")
    l = QVBoxLayout(f)
    l.setContentsMargins(0, 0, 0, 0)
    l.setSpacing(0)
    h = QHBoxLayout()
    if fold is not None:
        h.setContentsMargins(0, 0, 6 if right is not None else 0, 0)
        t = FoldHead(title, fold.get("summary"))
        h.addWidget(t, 1)
    else:
        h.setContentsMargins(12, 6, 8, 6)
        t = QLabel(title)
        t.setFont(font(12, QFont.DemiBold))
        t.setProperty("dim", True)
        h.addWidget(t)
        h.addStretch(1)
    if right is not None:
        h.addWidget(right)
    l.addLayout(h)
    line = QFrame()
    line.setFixedHeight(1)
    theme.styled(line, lambda: f"background: {theme.BORDER};")
    l.addWidget(line)
    for w in inside:
        l.addWidget(w, 1 if stretch else 0)
    f.head = t
    if fold is not None:
        qs, key = fold["qs"], fold["key"]
        body = [line, *inside]

        def show(on: bool, keep: bool = True):
            for w in body:
                w.setVisible(on)
            f.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred if on and stretch else QSizePolicy.Maximum)
            if keep:
                qs.setValue(key, bool(on))
            if fold.get("changed") is not None:
                fold["changed"](on)
        on = bool(qs.value(key, bool(fold.get("open", False)), type=bool))
        t.setChecked(on)
        show(on, False)
        t.toggled.connect(show)
    return f


class StudioLook(QWidget):
    def __init__(self, page):
        super().__init__()
        self.page, self.b = page, page.browse
        self.cols: dict[str, Lines] = {}
        top = QSplitter(Qt.Horizontal)
        top.setHandleWidth(1)
        for k, t in (("genre", "Genre"), ("artist", "Artist"), ("album", "Album")):
            l = Lines(t, 26)
            l.currentItemChanged.connect(lambda it, _o, k=k: self._pick(k, it))
            l.itemDoubleClicked.connect(lambda _it: self.table.m.ids and self.table._play(0))
            self.cols[k] = l
            box = QWidget()
            v = QVBoxLayout(box)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(0)
            lab = QLabel(t)
            lab.setFont(font(12, QFont.DemiBold))
            lab.setProperty("dim", True)
            lab.setContentsMargins(12, 6, 0, 6)
            v.addWidget(lab)
            v.addWidget(l, 1)
            box.setObjectName("studioCol")
            theme.styled(box, lambda: f"QWidget#studioCol {{ background: {theme.PANEL}; border-right: 1px solid {theme.BORDER}; border-bottom: 1px solid {theme.BORDER}; }}")
            top.addWidget(box)
        self.filter = SearchBox(self.b, "Filter, for example: format is lossless and rating at least 3", "Filter in {}, for example: format is lossless and rating at least 3")
        self.filter.setFont(font(13, mono=True))
        self.n = QLabel("")
        self.n.setProperty("dim", True)
        self.wrong = QLabel("")
        theme.styled(self.wrong, lambda: f"color: {theme.SELECT_TEXT};")
        self.wrong.hide()
        save, cols, helpb = QPushButton("Save as playlist"), QPushButton("Columns"), QPushButton("?")
        helpb.setFixedWidth(32)
        helpb.setStyleSheet("padding: 5px 0;")
        helpb.setToolTip("How filters are written")
        save.clicked.connect(lambda: page.save_filter(self.b.text))
        cols.clicked.connect(lambda: self.table.columns_menu(cols.mapToGlobal(QPoint(0, cols.height()))))
        helpb.clicked.connect(page.filter_help)
        self.save = save
        bar = QWidget()
        bar.setObjectName("studioBar")
        theme.styled(bar, lambda: f"QWidget#studioBar {{ background: {theme.PANEL}; border-bottom: 1px solid {theme.BORDER}; }}")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(10, 7, 10, 7)
        bl.setSpacing(8)
        self.place = QPushButton("")
        self.place.setToolTip("Only this is shown and searched. Click for all music.")
        self.place.setMaximumWidth(260)
        self.place.clicked.connect(lambda: self.b.go("albums"))
        # what a plain word finds: a song by its own name, or by its album's too, or albums only (their songs are shown)
        self.words_box = QComboBox()
        for k, t in WORDS:
            self.words_box.addItem(t, k)
        self.words_box.setAccessibleName("Search in")
        self.words_box.setToolTip("What a word you type finds: songs by their own names, by their album's too, or albums only, "
                                  "with all of their songs")
        w = str(page.qs.value("music/studio_words", "both"))
        self.words_box.setCurrentIndex(max(0, self.words_box.findData(w)))
        self.words_box.activated.connect(self._on_words)
        bl.addWidget(self.place)
        bl.addWidget(self.words_box)
        bl.addWidget(self.filter, 1)
        for w in (self.wrong, self.n, helpb, save, cols):
            bl.addWidget(w)
        self.table = SongTable(page, STUDIO_COLUMNS, "studio")
        low = QWidget()
        ll = QVBoxLayout(low)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(0)
        ll.addWidget(bar)
        self.welcome = Welcome(page)
        self.body = motion.pages(QStackedWidget(), 8)
        self.body.addWidget(self.table)
        self.body.addWidget(self.welcome)
        self.scanbar = ScanBar(page)
        ll.addWidget(self.body, 1)
        ll.addWidget(self.scanbar)
        v = QSplitter(Qt.Vertical)
        v.setHandleWidth(1)
        v.addWidget(top)
        v.addWidget(low)
        v.setSizes([220, 480])
        v.setCollapsible(1, False)
        # ---- the right side
        self.path = PathView(page.player)
        from .loudness import LoudnessPanel
        self.meters = LoudnessPanel(page)
        self.nexts = MiniQueue(page)
        pw = QWidget()
        pl = QVBoxLayout(pw)
        pl.setContentsMargins(12, 10, 10, 4)
        pl.addWidget(self.path)
        mw = QWidget()
        mm = QVBoxLayout(mw)
        mm.setContentsMargins(12, 8, 12, 6)
        side = QWidget()
        sl = QVBoxLayout(side)
        sl.setContentsMargins(10, 10, 10, 10)
        sl.setSpacing(10)
        p1 = panel("Signal path", pw, stretch=False, fold={"qs": page.qs, "key": "music/open_path", "summary": lambda: page.player.signal_word()[0]})
        for s in (page.player.songChanged, page.player.stateChanged):
            s.connect(p1.head.update)
        page.player.settingsChanged.connect(lambda _k: p1.head.update())
        self.p1 = p1
        tools = QWidget()                # a row of their own: in the panel's head they didn't fit
        tl = QGridLayout(tools)
        tl.setContentsMargins(0, 0, 0, 4)
        tl.setSpacing(4)
        for text, tip, slot in (("Analyzer", "Spectrum, spectrogram, phase and levels, in a window of its own (Ctrl+Shift+A)", page.show_analyzer),
                                ("Compare", "Versions side by side, switched in an instant, the waveform down to the sample, notes, a blind test (Ctrl+Shift+C)",
                                 lambda: page.show_compare()),
                                ("Deliver", "Export as you hear it or to a loudness target, and check files for faults (Ctrl+Shift+X)", lambda: page.show_deliver()),
                                ("Processors", "Every processor with its real settings, curves to drag, undo and chains (Ctrl+Shift+R)", lambda: page.show_processors()),
                                ("Monitor", "The level in dB, calibrated; dim; mono, the sides, one side alone; what the sound's path did (Ctrl+Shift+M)",
                                 lambda: page.show_monitor())):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setAutoDefault(False)
            b.setStyleSheet("QPushButton { padding: 2px 6px; }")
            b.setMinimumWidth(0)
            b.clicked.connect(slot)
            tl.addWidget(b, tl.count() // 3, tl.count() % 3)
        mm.addWidget(tools)
        mm.addWidget(self.meters)
        p2 = panel("Loudness and levels", mw, stretch=False)
        for p in (p1, p2):
            p.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.details = DetailsPanel(page)
        self.details.setMinimumHeight(260)
        sl.addWidget(p1)
        sl.addWidget(p2)
        # About the file: a button of its own, closed at first; open, it shares the height with what comes next
        self.about_panel = panel("About the file", self.details,
                                 fold={"qs": page.qs, "key": "music/open_about", "changed": self._about_open,
                                       "summary": lambda: os.path.basename(page.player.now().path) if page.player.now() is not None else ""})
        page.player.songChanged.connect(self.about_panel.head.update)
        sl.addWidget(self.about_panel)
        self.p3 = panel("Up next", self.nexts)
        sl.addWidget(self.p3, 1)
        self._sl = sl
        self._about_open(self.about_panel.head.isChecked())
        # The column scrolls when the window is low: what it holds (the signal path, the meters, the file) never makes the window
        # taller than the screen, where the bar with the play button and the time line would go out of sight.
        area = QScrollArea()
        area.setObjectName("studioSide")
        area.setWidget(side)
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setFocusPolicy(Qt.NoFocus)
        area.setStyleSheet("QScrollArea#studioSide, QScrollArea#studioSide > QWidget > QWidget { background: transparent; }")
        area.setMinimumWidth(250)
        area.setMaximumWidth(720)
        self.side = area
        h = QSplitter(Qt.Horizontal)
        h.setHandleWidth(1)
        h.addWidget(v)
        h.addWidget(area)
        h.setSizes([1000, 340])
        h.setStretchFactor(0, 1)
        h.setStretchFactor(1, 0)
        h.setCollapsible(0, False)
        self.bar = MusicBar(page, "studio")
        o = QVBoxLayout(self)
        o.setContentsMargins(0, 0, 0, 0)
        o.setSpacing(0)
        o.addWidget(h, 1)
        o.addWidget(self.bar)
        self.b.changed.connect(self._changed)
        self._stale = True

    def words(self) -> str:
        return str(self.words_box.currentData() or "both")

    def _on_words(self, _i):
        self.page.qs.setValue("music/studio_words", self.words())
        if self.b.text.strip():
            self.refresh("text")

    def show_song(self, r) -> bool:
        """The song chosen in the table, its album picked in the columns (page.go did that)"""
        if self.isVisible() and self._stale:
            self.refresh("place")
        ok = self.table.show_id(r.id)
        if ok:
            self.table.setFocus(Qt.OtherFocusReason)
        return ok

    def _about_open(self, on: bool):
        sl = getattr(self, "_sl", None)
        if sl is not None:
            sl.setStretchFactor(self.about_panel, 3 if on else 0)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.side.setVisible(self.width() >= 980)
        self.save.setVisible(self.width() >= 720)

    def showEvent(self, e):
        super().showEvent(e)
        if self._stale:
            self.refresh("place")

    def _changed(self, what):
        if not self.isVisible():
            self._stale = True
        elif what != "album":
            self.refresh(what)

    def _base(self, upto: str, text: bool = True) -> tuple[str, list]:
        where, args, _ = self.b.where(not upto or self.b.kind == "sounds", False, text, self.words())
        parts = [where] if where else []
        for k in ("genre", "artist", "album"):
            if k == upto:
                break
            v = self.b.picks[k]
            if v and k == "genre":
                parts.append("EXISTS (SELECT 1 FROM song_genres g WHERE g.song_id = s.id AND g.key = ?)")
                args = args + [v]
            elif v and k == "artist":
                parts.append("EXISTS (SELECT 1 FROM song_artists x WHERE x.song_id = s.id AND x.key = ?)")
                args = args + [v]
            elif v and k == "album":
                w, a = db.album_where(int(v))
                parts.append(w)
                args = args + a
        return " AND ".join(parts), args

    def _options(self, k: str, text: bool = True) -> list[tuple[str, int, str]]:
        where, args = self._base(k, text)
        w = f" WHERE {where}" if where else ""
        q = {"genre": f"SELECT min(sg.name), count(*), sg.key FROM song_genres sg JOIN songs s ON s.id = sg.song_id LEFT JOIN albums a ON a.id = s.album_id{w} GROUP BY sg.key ORDER BY sg.key",
             "artist": f"SELECT min(sa.name), count(*), sa.key FROM song_artists sa JOIN songs s ON s.id = sa.song_id LEFT JOIN albums a ON a.id = s.album_id{w} GROUP BY sa.key ORDER BY sa.key",
             "album": f"SELECT a.title, count(*), a.id FROM songs s JOIN albums a ON a.id = s.album_id{w} GROUP BY a.id ORDER BY a.title_key, a.year"}[k]
        out = [(n, c, str(key)) for n, c, key in self.page.lib.db.execute(q, args)]
        if k == "album":      # the favourites, as an album of their own, first
            n = self.page.lib.db.execute(f"SELECT count(*) FROM songs s LEFT JOIN albums a ON a.id = s.album_id WHERE s.fav = 1"
                                         + (f" AND {where}" if where else ""), args).fetchone()[0]
            if n:
                out.insert(0, (db.LIKED_NAME, n, str(db.LIKED)))
        return out

    def _pick(self, k, it):
        if it is None or self._filling:
            return
        self.b.picks[k] = it.data(Qt.UserRole) or ""
        keys = ("genre", "artist", "album")
        self._fill(keys[keys.index(k) + 1:])
        self._songs()

    _filling = False

    def _fill(self, keys):
        self._filling = True
        for k in keys:
            opts = self._options(k)
            l = self.cols[k]
            l.setUpdatesEnabled(False)
            l.clear()
            l.add("All", len(opts), "")
            pick, row = self.b.picks[k], 0
            for i, (name, n, key) in enumerate(opts[:20000]):
                l.add(name, n, key)
                if key == pick:
                    row = i + 1
            if pick and not row:  # a search stays in what's chosen, even when nothing of it is found
                name = next((n for n, _, key in self._options(k, False) if key == pick), None) if self.b.text.strip() or self.b.chips else None
                if name is not None:
                    it = l.add(name, "0", pick)
                    row = l.row(it)
                else:
                    self.b.picks[k] = ""
            l.setCurrentRow(row)
            l.scrollToItem(l.item(row))
            l.setUpdatesEnabled(True)
        self._filling = False

    def _songs(self):
        where, args = self._base("")
        plain = not any(self.b.picks.values())
        if plain and self.b.kind in ("playlist", "recent", "often"):
            self.b.fill(self.table.m, self.words())
        else:
            self.table.m.fold = self.b.kind != "duplicates"
            self.table.m.load(where, args, self.b.song_order() or db.ORDERS["artist"])
        self.table.unsorted()
        self.n.setText(count(len(self.table.m.ids), "sound" if self.b.kind == "sounds" else "song"))
        lib = self.page.lib
        self.body.setCurrentWidget(self.table if self.table.m.ids or lib.counts()[0] else self.welcome)

    def refresh(self, what: str = ""):
        self._stale = False
        _, _, wrong = self.b.where(words=self.words())
        self.wrong.setText(wrong)
        self.wrong.setVisible(bool(wrong))
        place = self.b.title() if self.b.kind not in dict(SECTIONS) else ""
        self.place.setVisible(bool(place))
        self.place.setText(elide(place, self.place.font(), 190) + "  ✕")
        self._fill(("genre", "artist", "album"))
        self._songs()


# ---------------------------------------------------------------------- Stage
OVER = (2, 14, 6, 9, 15, 3, 12)      # angles that show much of the world, for folders


def fold_name(t) -> str:
    return db.fold(str(t or ""))


class StageLook(QWidget):
    """The map of the albums, over the scene seen from above."""
    bare = None          # while it's the screen saver

    def __init__(self, page):
        super().__init__()
        theme.keep_dark(self)       # over the scene: Dark's words and controls in every look
        self.page, self.b = page, page.browse
        self.scene = StageScene(page.player, above=True)
        self.scene.failed.connect(page.stage_failed)
        self.map = StageMap(page)
        self.map.setParent(self.scene)
        self.map.chosen.connect(self._on_album)
        self.map.played.connect(page.play_album)
        self.map.groupChosen.connect(self._on_group)
        self.map.menuWanted.connect(lambda a, at: context_menu(page, page.lib.album_songs(a), self, at))
        self.flow = SongFlow(page)       # the songs of a folder, over the map
        self.flow.setParent(self.scene)
        self.flow.hide()
        self.flow.left.connect(self._leave_place)
        self.flow.entered.connect(lambda path: self._to_folder(path, 1))
        self.flow.wentUp.connect(lambda _k, path: self._to_folder(path, -1))
        self._root, self._way = "", 0
        self.search = SearchBox(self.b, "Find something and fly to it", "Search in {}")
        self.search.setParent(self.scene)
        self.search.setFixedHeight(40)
        self.search.setStyleSheet("QLineEdit { background: rgba(8,9,20,205); border: 1px solid rgba(255,255,255,40); border-radius: 20px; padding: 0 16px; color: #ffffff; font-size: 14px; }"
                                  "QLineEdit:focus { border-color: #ff9a68; }")
        self.search.returnPressed.connect(self._fly)
        self.n = QLabel("", self.scene)
        self.n.setStyleSheet("color: #d4d7e6; background: rgba(8,9,20,170); border-radius: 10px; padding: 3px 10px;")
        self.scanbar = ScanBar(page, True)
        self.welcome = Welcome(page, True)
        for x in (self.scanbar, self.welcome):
            x.setParent(self.scene)
        page.scanChanged.connect(lambda: self.isVisible() and self._place())
        self.card = QFrame(self.scene)
        self.card.setObjectName("stageCard")
        self.card.setStyleSheet("QFrame#stageCard { background: rgba(8,9,20,222); border: 1px solid rgba(255,255,255,26); border-radius: 10px; } QLabel { background: transparent; }")
        self.cover = CoverView(page.covers, 84)
        self.title, self.info, self.more = Elided("", 18, QFont.DemiBold, "#ffffff"), Elided("", 13, QFont.Normal, "#c3c7da"), Elided("", 12.5, QFont.Normal, "#c3c7da")
        self.tracks = TrackList(page, 1, clear=True)
        self.tracks.rh = 30
        from PySide6.QtWidgets import QScrollArea
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.tracks)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        self.play = QPushButton("Play")
        self.play.setProperty("accent", True)
        self.play.setFixedHeight(40)
        self.play.clicked.connect(lambda: self.map.sel and page.play_album(self.map.sel))
        self.add = QPushButton("Queue")
        self.add.setFixedHeight(40)
        self.add.clicked.connect(lambda: self.map.sel and page.player.add(page.lib.album_songs(self.map.sel)))
        close = button("close", "Close", 30, 11, "#d4d7e6")
        close.clicked.connect(lambda: self.map.select(0))
        names = QVBoxLayout()
        names.setSpacing(2)
        names.addWidget(self.title)
        names.addWidget(self.info)
        names.addWidget(self.more)
        names.addStretch(1)
        t = QHBoxLayout()
        t.setSpacing(12)
        t.addWidget(self.cover)
        t.addLayout(names, 1)
        t.addWidget(close, 0, Qt.AlignTop)
        b = QHBoxLayout()
        b.addWidget(self.play, 1)
        b.addWidget(self.add)
        cl = QVBoxLayout(self.card)
        cl.setContentsMargins(16, 16, 12, 14)
        cl.setSpacing(12)
        cl.addLayout(t)
        cl.addWidget(self.scroll, 1)
        cl.addLayout(b)
        self.card.hide()
        keep = self.cover.sizePolicy()
        keep.setRetainSizeWhenHidden(True)
        self.cover.setSizePolicy(keep)
        self.by = QPushButton("", self.scene)
        self.by.setToolTip("How the albums are put together")
        self.place = QPushButton("", self.scene)
        self.place.setToolTip("Only this is shown and searched. Click for all music.")
        for x in (self.by, self.place):
            x.setCursor(Qt.PointingHandCursor)
            x.setStyleSheet("QPushButton { background: rgba(8,9,20,205); border: 1px solid rgba(255,255,255,40); border-radius: 14px; padding: 5px 14px; color: #ffffff; }"
                            "QPushButton:hover, QPushButton:focus { border-color: #ff9a68; }")
        self.by.clicked.connect(lambda: self.set_by({"genre": "folder", "folder": "energy"}.get(self.by_, "genre")))
        self.place.clicked.connect(self._leave_place)
        self.by_ = str(page.qs.value("music/map", ""))
        self.fx = FxLayer(self.scene)
        self._shown = 0
        self._beat_seen = 0.0
        self._beats = QTimer(self, interval=33, timeout=self._on_beat)
        self.bar = MusicBar(page, "stage")
        o = QVBoxLayout(self)
        o.setContentsMargins(0, 0, 0, 0)
        o.setSpacing(0)
        o.addWidget(self.scene, 1)
        o.addWidget(self.bar)
        self.scene.installEventFilter(self)
        self.b.changed.connect(self._changed)
        self._stale = True
        self.bar.setStyleSheet("QFrame#musicBar { background: #070812; border-top: 1px solid rgba(255,255,255,24); }")

    def eventFilter(self, o, e):
        if o is self.scene and e.type() == e.Type.Resize:
            self._place()
        return False

    def back_from_bare(self):
        self.scanbar.refresh()
        if self._stale:
            self.refresh("")

    def _place(self):
        if self.bare is not None:
            return
        w, h = self.scene.width(), self.scene.height()
        cw = min(340, int(w * .44)) if self.card.isVisibleTo(self.scene) else 0
        self.map.setGeometry(0, 0, w, h)
        self.flow.setGeometry(0, 0, w, h)
        self.map.set_pad(cw + 22 if cw else 0, self.isVisible())
        self.search.setGeometry(20, 16, min(340, max(140, w - cw - 40)), 40)
        x = self.search.geometry().right() + 12
        for b in (self.by, self.place, self.n):
            b.adjustSize()
            if b.isVisibleTo(self.scene):
                b.move(x, 36 - b.height() // 2)
                x += b.width() + 8
        if not self._sliding():
            self.card.setGeometry(w - cw - 14, 14, cw, h - 28)
        self.fx.setGeometry(0, 0, w, h)
        sw = min(620, max(200, w - cw - 40))
        self.scanbar.setGeometry(20, h - 64, sw, 46)
        none = not self.map.albums
        self.welcome.setVisible(none)
        if none:
            ww, wh = min(620, w - 40), min(300, h - 150)
            self.welcome.setGeometry((w - ww) // 2, max(66, (h - wh) // 2), ww, wh)
        if none:
            self.map.hide()
        elif not self.map.isVisibleTo(self.scene) and not self.flow.open:
            self.map.setVisible(True)

    def showEvent(self, e):
        super().showEvent(e)
        if self._stale:
            self.refresh("")
        self._beats.start()
        self._place()

    def _changed(self, what):
        if not self.isVisible():
            self._stale = True
        else:
            self.refresh(what)

    def refresh(self, what: str = ""):
        self._stale = self.bare is not None
        if self._stale:
            return
        if what != "album":
            lib = self.page.lib
            if what in ("", "place", "library"):
                albums = lib.albums("", "title")
                if what != "place" or albums != self.map.albums or not self.map.albums:
                    self._group(albums)
                    self.map.songs = {a[0]: a[5] or 0 for a in albums}
                    self.map.set_albums(albums)
                place = self.b.title() if self.b.kind not in dict(SECTIONS) else ""
                self.place.setVisible(bool(place))
                self.place.setText(elide(place, self.place.font(), 220) + "  ✕")
                self.by.setText(BY_TEXT.get(self.by_, "By genre"))
                self.by.setVisible(bool(albums) and self.width() > 700 and not place)
            if self._songs(what):
                self.map.set_found(None)
                self.n.setText(count(len(self.flow.heads), "sound" if self.b.kind == "sounds" else "song"))   # a song here twice counts once
            else:
                where, args, _ = self.b.where(False)
                found = {a[0] for a in lib.albums("", "title", where, args)} if where else None
                self.map.set_found(found)
                self.n.setText(count(len(found), "album") if found is not None else count(len(self.map.albums), "album"))
            self._place()
        if self.flow.open:
            if self.map.sel:
                self.map.sel = 0
                self._show_card()
        elif self.b.album != self.map.sel:
            self.map.sel = self.b.album if self.b.album in self.map.by_id else 0
            self._show_card()
            self._angle(self.map.sel)
            self.map.update()
        elif what in ("", "place", "library", "text"):
            self._show_card()

    # ---- the songs of a folder
    def _songs(self, what: str) -> bool:
        """Shows the list of songs if a place is chosen, the map if none is. Says which."""
        b, f = self.b, self.flow
        if b.kind in dict(SECTIONS) or not self.map.albums and not self.page.lib.sounds():
            if f.open:
                f.away()
                self.map.show_(bool(self.map.albums))
                self.map.setFocus(Qt.OtherFocusReason)
            return False
        path = os.path.normcase(str(b.value)) if b.kind == "folder" else ""
        new = not f.open
        if new or b.kind != "folder" or not self._root or not (path.rstrip("\\") + "\\").startswith(os.path.normcase(self._root).rstrip("\\") + "\\"):
            self._root = str(b.value) if b.kind == "folder" else ""
        way = (self._way or 1) if what in ("place", "") and (new or f.key != (b.kind, str(b.value))) else 0
        self._way = 0
        f.setGeometry(0, 0, self.scene.width(), self.scene.height())
        f.load(b, self._root, 1 if new else way)
        if new:
            f.come()
            for x in (self.search, self.by, self.place, self.n, self.scanbar, self.card, self.fx):
                x.raise_()
            self.map.show_(False)
        if way or new:
            if not self.search.hasFocus():
                f.setFocus(Qt.OtherFocusReason)
        return True

    def _to_folder(self, path, way: int):
        self._way = way
        self.scene.wave(1.2)
        k = OVER[sum(map(ord, str(path))) % len(OVER)]
        self.scene.director.go(k if k != self.scene.director.kind else OVER[(OVER.index(k) + 1) % len(OVER)], 3.0)
        self.b.go("folder", path)

    def _fly(self):
        if self.flow.open:
            self.flow.go(0)
            self.flow.setFocus(Qt.OtherFocusReason)
            return
        if self.b.in_album:  # what was looked for is in the card
            return
        f = self.map.found
        ids = [a for a in self.map.albums if f is None or a[0] in f]
        if ids and self.b.text.strip():
            q = db.fold(self.b.text)
            best = min(ids, key=lambda a: (not db.fold(a[1]).startswith(q), q not in db.fold(a[1]), a[1]))
            self.map.select(best[0])
            self.map.fly(best[0])

    # ---- groups
    def _group(self, albums):
        """By folder, or by genre: at first whichever tells them apart."""
        if str(self.page.qs.value("music/map", "")) not in ("genre", "folder", "energy"):
            self.by_ = "genre" if not albums or sum(bool(a[7]) for a in albums) > len(albums) * .5 else "folder"
        if self.by_ == "genre":
            self.map.of = None
            return
        if self.by_ == "energy":  # from calm to lively: each album by how lively its songs are, on the whole
            mean = {a: e for a, e in self.page.lib.db.execute("SELECT album_id, avg(energy) FROM songs WHERE album_id IS NOT NULL "
                                                                 "AND energy IS NOT NULL GROUP BY album_id")}

            def by_energy(a):
                e = mean.get(a[0])
                if e is None:
                    return "~", "Not worked out yet", None
                k = next((i for i, (top, _n) in enumerate(ENERGY_BANDS) if e < top), len(ENERGY_BANDS) - 1)
                return str(k), ENERGY_BANDS[k][1], None
            by_energy.ordered = True
            self.map.of = by_energy
            return
        lib = self.page.lib
        heads = lib._heads()
        folder = {a: lib.head_of(f, heads) for a, f in lib.db.execute("SELECT album_id, min(folder) FROM songs WHERE album_id IS NOT NULL GROUP BY album_id")}
        counts: dict[str, int] = {}
        for f in folder.values():
            counts[f] = counts.get(f, 0) + 1
        parts = kids_of(tree_of(list(counts.items())), False)
        while len(parts) < 7:  # the largest is taken apart until there are enough of them
            big = max((x for x in parts if x[1].kids), key=lambda x: x[1].total, default=None)
            if big is None or big[1].total < 3 or len(parts) > 1 and len(big[1].kids) * 2 > big[1].total:
                break  # folders of one album each don't tell more than the albums do
            parts.remove(big)
            parts += kids_of(big[1], False)
            if big[1].n:
                parts.append((big[0], type("Own", (), {"path": big[1].path, "kids": {}, "total": big[1].n, "own": True})()))
        keys = sorted(((n.path.rstrip("\\").lower() + "\\", label, n.path) for label, n in parts), key=lambda k: -len(k[0]))

        def of(a):
            f = folder.get(a[0], "").rstrip("\\").lower() + "\\"
            for key, label, path in keys:
                if f.startswith(key):
                    return key, label.rsplit("\\", 1)[-1] or label, ("folder", path)
            return "~", "Other", None
        self.map.of = of

    def set_by(self, by: str):
        self.by_ = by
        self.page.qs.setValue("music/map", by)
        self.by.setText(BY_TEXT.get(by, "By genre"))
        self._group(self.map.albums)
        self.map.set_albums(self.map.albums)
        self.map.fit()
        self.scene.wave(1.2)
        self.fx.sweep(QColor("#8ea6ff"))
        self.page.tell(self.by.text())
        self._place()

    def _on_group(self, what, ids):
        """A folder or genre on the map was clicked."""
        again = what is not None and (self.b.kind, self.b.value) == tuple(what)
        i = next((k for k, g in enumerate(self.map.layout_.genres) if g[4] == ids), -1)
        at = self.map.label_at(i) if i >= 0 else QPointF(self.map.rect().center())
        c = self._colour(ids[0]) if ids else QColor("#ff9a68")
        for k in range(2):
            self.fx.ring(at, c, 150 + 150 * k, 1.1, k * .14, 5 - k)
        self.fx.sparks(at, c, 26, 280)
        self.fx.sweep(c, 1.1, .1)
        self.scene.wave(1.8)
        self.scene.colour(c)
        if again:
            self._leave_place()
            return
        self.map.select(0)
        self.scene.director.go(OVER[(i * 3 + len(ids)) % len(OVER)], 3.0)
        if what is None:  # what's in none: seen from nearer
            self.map.fly_to(ids)
            return
        pm, frm = (self.map._group_thumb(i), self.map.thumb(i)) if i >= 0 else (None, None)
        self.b.go(*what)
        to = next((r for r, k in self.flow._crumb_rects() if k == len(self.flow.crumbs) - 1), None)
        if pm is not None and to is not None and self.flow.open:
            self.fx.fly(pm, frm, to, None, .55, False)

    def _leave_place(self):
        self.b.go("albums")
        self.map.fit()
        self.scene.director.go(-1, 3.2)
        self.scene.colour(None)

    # ---- an album
    def _colour(self, album: int) -> QColor:
        a = self.map.by_id.get(album)
        c = QColor(a[8]) if a and a[8] else QColor()
        if not c.isValid():
            c = QColor.fromHslF((album * .381966) % 1.0, .75, .62)
        h, s, v, _ = c.getHsvF()
        return QColor.fromHsvF(max(0.0, h), max(.35, s), max(.75, v))

    def _angle(self, album: int):
        if album:
            k = (album * 7 + 3) % len(SHOTS)
            self.scene.director.go(k if k != self.scene.director.kind else (k + 5) % len(SHOTS))
            self.scene.colour(self._colour(album))
            self.scene.wave()
        else:
            self.scene.director.go(-1 if self.b.kind in dict(SECTIONS) else OVER[0], 3.2)
            self.scene.colour(None)

    def _on_album(self, a):
        old = self._shown
        self._shown = a
        self.b.set_album(a)
        self._show_card(bool(a and not old))
        if a and a != old:
            self._burst(a)
        elif not a and old:
            self._angle(0)

    def _burst(self, a: int):
        """What happens when an album is clicked."""
        x, c = self.map.by_id[a], self._colour(a)
        at, s = self.map.at(a), self.map.size_of(a)
        self._angle(a)
        self.fx.flash(at, c, max(120.0, s * 2.6))
        for k in range(2):
            self.fx.ring(at, c, max(160.0, s * 2.4) + 130 * k, .95, k * .12, 6)
        self.fx.ring(at, QColor(255, 154, 104), s * 1.0, .6, .05, 4, True)
        self.fx.sparks(at, c)
        mine = fold_name(x[2])
        others = [b[0] for b in self.map.albums if b[0] != a and mine and fold_name(b[2]) == mine][:14]
        if others:
            self.fx.lines(lambda: [self.map.at(i) for i in [a] + others if i in self.map.layout_.spots], c.lighter(130))
        pm = self.page.covers.get(x[4], 360) or drawn(x[1], x[2], 160)
        self.cover.setVisible(False)
        to = QRectF(self.cover.rect()).translated(QPointF(self._card_to() + self.cover.mapTo(self.card, QPoint(0, 0))))
        self.fx.fly(pm, QRectF(at.x() - s / 2, at.y() - s / 2, s, s), to, lambda: self._landed(to, c))
        self.tracks.appear()

    def _landed(self, to: QRectF, c: QColor):
        self.cover.setVisible(True)
        if self.card.isVisible():
            self.fx.ring(to.center(), c, 90, .5, 0, 4, True)

    def _card_to(self) -> QPoint:
        cw = min(340, int(self.scene.width() * .44))
        return QPoint(self.scene.width() - cw - 14, 14)

    _slide = None

    def _sliding(self) -> bool:
        try:
            return self._slide is not None and self._slide.state() == self._slide.State.Running
        except RuntimeError:  # it has ended
            self._slide = None
            return False

    def _on_beat(self):
        if self.flow.isVisible() or self.bare is not None:
            return
        pu = self.scene.pulse
        self.map.beat = 0.0 if len(self.map.albums) > 600 or self.page.player.paused or not self.page.player.playing else max(0.0, pu.beat * (1 - (time.perf_counter() - pu.beat_at) / .45))
        now = self.page.player.now()
        if now is not None and now.album_id in self.map.by_id and (self.map.beat or self._beat_seen):
            r = self.map.around_playing()
            if r is not None and r.intersects(self.map.rect()):
                self.map.update(r)
            if pu.beat_at != self._beat_seen and self.map.beat > .35 and self.map.unit() > 40:
                self.fx.ring(self.map.at(now.album_id), QColor(255, 122, 61), self.map.unit() * .95, .75, 0, 2.5)
        self._beat_seen = pu.beat_at

    def hideEvent(self, e):
        self._beats.stop()
        self.fx.clear()
        super().hideEvent(e)
        if self.bare is not None and not e.spontaneous():
            QTimer.singleShot(0, self, lambda: self.bare is not None and self.bare.end(True))

    def _show_card(self, new: bool = False):
        x = self.map.by_id.get(self.map.sel)
        self.card.setVisible(x is not None)
        self._shown = self.map.sel
        if x is not None and new:
            to = self._card_to()
            cw = min(340, int(self.scene.width() * .44))
            self.card.setGeometry(to.x(), to.y(), cw, self.scene.height() - 28)
            self._slide = slide(self.card, QPoint(self.scene.width() + 10, to.y()), to)
        if x is not None:
            lib = self.page.lib
            rows = lib.album_songs(x[0])
            all_ = len(lib.one_each_rows(rows))         # a song here twice 1:1 counts once, as it's listed
            if self.b.in_album == x[0]:
                where, args, _ = self.b.where()
                rows = lib.songs(where, args, db.IN_ALBUM)
            once = lib.one_each_rows(rows)
            self.cover.set(x[4], x[1], x[2])
            self.title.setText(x[1])
            self.info.setText(x[2])
            self.more.setText(", ".join(t for t in (str(x[3]) if x[3] else "", f"{len(once)} of {count(all_, 'song')}" if len(once) != all_ else count(all_, "song"), long_time(sum(r.duration or 0 for r in once))) if t))
            self.tracks.set(rows)
            self.scroll.verticalScrollBar().setValue(0)
            if self._want_song:
                self._mark_song()
        self._place()

    _want_song = 0

    def show_song(self, r) -> bool:
        """The song chosen on its album's card: the map flies there (page.go), the album is chosen as a click would, and the card
        shows the song when it's up"""
        self._want_song = r.id
        if r.album_id in self.map.by_id and self.map.sel != r.album_id:
            self.map.select(r.album_id)        # its card opens (_on_album → _show_card marks the song)
        elif self.card.isVisible():
            self._mark_song()
        return r.album_id in self.map.by_id

    def _mark_song(self):
        k = self.tracks.mark(self._want_song)
        if k >= 0:
            self._want_song = 0
            self.scroll.ensureVisible(0, int(k * self.tracks.rh + self.tracks.rh / 2), 0, 80)


__all__ = ["Browse", "LibraryLook", "StudioLook", "StageLook", "MiniQueue", "SearchBox", "Lines", "panel", "QButtonGroup", "QLabel"]
