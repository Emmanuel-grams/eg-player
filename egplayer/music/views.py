"""Songs in a table, albums in a grid, songs of an album in a list. What's shown is asked of the library piece by piece, so a hundred
thousand songs are no more work than a hundred."""
from __future__ import annotations

import os
import time

from PySide6.QtCore import QAbstractTableModel, QMimeData, QModelIndex, QPoint, QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDrag, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractItemView, QAbstractScrollArea, QApplication, QHeaderView, QStyle, QStyledItemDelegate, QTableView, QWidget

from .. import theme
from .covers import drawn
from .db import Row
from .ui import clock, context_menu, count, elide, font

# key: (title, width, right, what's shown, how it's sorted)
COLUMNS = {
    "track": ("#", 46, True, lambda r: str(r.track) if r.track else "", "s.disc, s.track"),
    "title": ("Title", 230, False, lambda r: r.title, "s.title_key"),
    "artist": ("Artist", 160, False, lambda r: r.artist, "s.artist_key, a.year, a.title_key, s.disc, s.track"),
    "album": ("Album", 175, False, lambda r: r.album if r.album_id else os.path.basename(os.path.dirname(r.path)), "a.title_key, s.album_id, s.disc, s.track, s.folder"),
    "time": ("Time", 64, True, lambda r: clock(r.duration), "s.duration"),
    "format": ("Format", 104, False, lambda r: r.format, "s.codec, s.bits, s.rate, s.bitrate"),
    "lufs": ("LUFS", 62, True, lambda r: f"{r.lufs:.1f}" if r.lufs is not None else "", "s.lufs"),
    "bpm": ("BPM", 54, True, lambda r: f"{r.bpm or r.abpm:.0f}" if r.bpm or r.abpm else "", "coalesce(nullif(s.bpm, 0), s.abpm)"),
    "key": ("Key", 58, False, lambda r: r.mkey or r.akey or "", "coalesce(nullif(s.mkey, ''), s.akey)"),
    "energy": ("Energy", 62, True, lambda r: f"{r.energy * 100:.0f}" if r.energy is not None else "", "s.energy"),
    "rating": ("Rating", 84, False, lambda r: "", "s.rating"),
    "year": ("Year", 56, True, lambda r: str(r.year) if r.year else "", "s.year"),
    "genre": ("Genre", 120, False, lambda r: r.genre, "s.genre"),
    "composer": ("Composer", 150, False, lambda r: r.composer, "s.composer"),
    "plays": ("Plays", 56, True, lambda r: str(r.plays) if r.plays else "", "s.plays"),
    "bitrate": ("kbit/s", 66, True, lambda r: f"{r.bitrate / 1000:.0f}" if r.bitrate else "", "s.bitrate"),
    "fav": ("♥", 34, False, lambda r: "", "s.fav"),
}
MONO = {"track", "time", "format", "lufs", "bpm", "key", "energy", "year", "plays", "bitrate"}
PILL_W = 40


def pill_rect(cell: QRectF) -> QRectF:
    """Where the +1 of a song that's here more than once is, in its title's cell"""
    return QRectF(cell.right() - 8 - PILL_W, cell.center().y() - 9, PILL_W, 18)


def draw_pill(p: QPainter, r: QRectF, n: int, opened: bool):
    """+1: how many more copies there are; a click shows them under it"""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(theme.ACCENT if opened else theme.BORDER), 1))
    p.setBrush(QColor(theme.SELECT if opened else theme.PANEL_2))
    p.drawRoundedRect(r.adjusted(.5, .5, -.5, -.5), 9, 9)
    p.setPen(QColor(theme.SELECT_TEXT if opened else theme.TEXT_DIM))
    p.setFont(font(11, QFont.DemiBold))
    p.drawText(r.adjusted(7, 0, -15, 0), int(Qt.AlignLeft | Qt.AlignVCenter), f"+{n}")
    if theme.icon_families():
        p.setFont(theme.icon_font(8))
        p.drawText(QRectF(r.right() - 16, r.top(), 12, r.height()), Qt.AlignCenter, theme.ICONS["up" if opened else "down"])
    p.restore()


def draw_held(p: QPainter, right: float, top: float, h: float, colour: QColor) -> float:
    """The mark of a song that never plays by itself, ending at right; says where what's left of it ends"""
    p.save()
    p.setPen(colour)
    if theme.icon_families():
        p.setFont(theme.icon_font(11))
        p.drawText(QRectF(right - 16, top, 16, h), Qt.AlignCenter, theme.ICONS["blocked"])
    else:
        p.setFont(font(11))
        p.drawText(QRectF(right - 16, top, 16, h), Qt.AlignCenter, "⊘")
    p.restore()
    return right - 20


def copies_word(n: int) -> str:
    return "1 more copy" if n == 1 else f"{n} more copies"


class SongModel(QAbstractTableModel):
    def __init__(self, page, columns: list[str], parent=None):
        super().__init__(parent)
        self.page, self.cols = page, list(columns)
        self.ids: list[int] = []          # the lines shown: a song, and the copies of it that are opened under it
        self._rows: dict[int, Row] = {}
        self.sorted = ("", False)
        self.query = ("", [])
        self.order = ""
        self.fixed = False        # a playlist: in its own order
        # 1:1 copies of a song (db.Library.twins): one line, the others under it once its +1 is clicked. fold: whether they're put
        # together here (not among the duplicates, nor in a playlist made by hand); set before load
        self.fold = True
        self.base: list[int] = []         # every song, in order, copies too
        self.heads: list[int] = []
        self.alts: dict[int, list[int]] = {}
        self.opened: set[int] = set()
        self.under: dict[int, int] = {}   # a copy shown: the song it's a copy of

    def load(self, where: str, args, order: str):
        self.beginResetModel()
        self.query, self.order, self.fixed = (where, list(args)), order, False
        self.sorted = ("", False)
        self._set(self.page.lib.ids(where, args, order))
        self._rows.clear()
        self.endResetModel()

    def load_ids(self, ids: list[int]):
        self.beginResetModel()
        self.query, self.order, self.fixed, self.sorted = ("", []), "", True, ("", False)
        self._set(list(ids))
        self._rows.clear()
        self.endResetModel()

    def _set(self, base: list[int]):
        self.base = base
        if self.fold:
            self.heads, self.alts = self.page.lib.one_each(base)
        else:
            self.heads, self.alts = list(base), {}
        self.opened &= set(self.alts)
        self._lay()

    def _lay(self):
        ids, under = [], {}
        for h in self.heads:
            ids.append(h)
            if h in self.opened:
                for a in self.alts.get(h, ()):
                    ids.append(a)
                    under[a] = h
        self.ids, self.under = ids, under

    def toggle(self, head: int) -> bool:
        """Shows the copies of a song under it, or hides them; says whether they're shown now"""
        alts = self.alts.get(head)
        if not alts or head not in self.ids:
            return False
        k, n = self.ids.index(head), len(alts)
        if head in self.opened:
            self.beginRemoveRows(QModelIndex(), k + 1, k + n)
            self.opened.discard(head)
            self._lay()
            self.endRemoveRows()
            return False
        self.beginInsertRows(QModelIndex(), k + 1, k + n)
        self.opened.add(head)
        self._lay()
        self.endInsertRows()
        return True

    def set_columns(self, cols):
        self.beginResetModel()
        self.cols = list(cols)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.ids)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.cols)

    def row(self, i: int) -> Row | None:
        if not 0 <= i < len(self.ids):
            return None
        r = self._rows.get(self.ids[i])
        if r is None:
            lo = max(0, i - 60)
            if len(self._rows) > 4000:
                self._rows.clear()
            self._rows.update(self.page.lib.rows([x for x in self.ids[lo:lo + 240] if x not in self._rows]))
            r = self._rows.get(self.ids[i])
        return r

    def all_rows(self, most: int = 20000) -> list[Row]:
        ids = self.ids[:most]
        got = self.page.lib.rows(ids)
        return [got[i] for i in ids if i in got]

    def headerData(self, s, o, role=Qt.DisplayRole):
        if o == Qt.Horizontal and 0 <= s < len(self.cols):
            c = COLUMNS[self.cols[s]]
            if role == Qt.DisplayRole:
                return c[0]
            if role == Qt.TextAlignmentRole:
                return int((Qt.AlignRight if c[2] else Qt.AlignLeft) | Qt.AlignVCenter)
        return None

    def data(self, ix, role=Qt.DisplayRole):
        r = self.row(ix.row())
        if r is None:
            return None
        key = self.cols[ix.column()]
        if role == Qt.DisplayRole:
            return COLUMNS[key][3](r)
        if role == Qt.AccessibleTextRole:
            if key == "title":
                n = len(self.alts.get(r.id, ()))
                more = [f"{copies_word(n)}, {'shown' if r.id in self.opened else 'hidden'}" if n else "",
                        "a copy" if r.id in self.under else "", "never plays by itself" if self.page.lib.is_held(r) else ""]
                return ", ".join([r.title] + [x for x in more if x])
            return f"{r.rating or 0} of 5 stars" if key == "rating" else ("favourite" if r.fav else "") if key == "fav" else COLUMNS[key][3](r)
        if role == Qt.ToolTipRole and key == "title":
            n = len(self.alts.get(r.id, ()))
            more = [f"Also here as {copies_word(n)}: click +{n} to {'hide' if r.id in self.opened else 'show'} {'it' if n == 1 else 'them'}" if n else "",
                    "Another copy of the song above" if r.id in self.under else "",
                    "Never plays by itself: only when you choose it" if self.page.lib.is_held(r) else ""]
            return "\n".join([r.title] + [x for x in more if x]) if r.title else None
        if role == Qt.ToolTipRole and key in ("title", "artist", "album", "genre", "composer"):
            return COLUMNS[key][3](r) or None
        if role == Qt.UserRole:
            return r
        return None

    def flags(self, ix):
        return Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled

    def sort(self, col: int, order=Qt.AscendingOrder):
        if not 0 <= col < len(self.cols):
            return
        key, down = self.cols[col], order == Qt.DescendingOrder
        self.beginResetModel()
        self.sorted = (key, down)
        o = COLUMNS[key][4]
        if down:
            o = ", ".join(x.strip() + " DESC" if i == 0 else x.strip() for i, x in enumerate(o.split(",")))
        if self.fixed:
            place = {x: i for i, x in enumerate(self.page.lib.ids(order=o))}
            self._set(sorted(self.base, key=lambda x: place.get(x, 1 << 30)))
        else:
            self._set(self.page.lib.ids(*self.query, o))
        self.endResetModel()

    def changed_rows(self):
        self._rows.clear()
        if self.ids:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.ids) - 1, len(self.cols) - 1))

    def mimeTypes(self):
        return ["text/uri-list"]

    def mimeData(self, ixs):
        m = QMimeData()
        rows = sorted({i.row() for i in ixs})[:2000]
        m.setUrls([QUrl.fromLocalFile(r.path) for r in map(self.row, rows) if r is not None])
        return m


class SongDelegate(QStyledItemDelegate):
    def __init__(self, page, parent=None):
        super().__init__(parent)
        self.page = page

    def paint(self, p, o, ix):
        m = ix.model()
        r = m.row(ix.row())
        if r is None:
            return
        key = m.cols[ix.column()]
        now = self.page.player.now()
        on = now is not None and now.path == r.path and now.sub == r.sub
        sel = bool(o.state & QStyle.State_Selected)
        if sel:
            p.fillRect(o.rect, QColor(theme.pick("#33343b", "#e2e2e8") if not on else theme.pick("#4a2c1b", "#f8d4c3")))
        elif on:
            p.fillRect(o.rect, QColor(theme.SELECT))
        elif o.state & QStyle.State_MouseOver:
            p.fillRect(o.rect, QColor(theme.HOVER))
        elif ix.row() % 2:
            p.fillRect(o.rect, QColor(theme.PANEL))
        copy = r.id in m.under
        c = QColor(theme.SELECT_TEXT if on else theme.TEXT_DIM if copy else theme.TEXT)
        rect = o.rect.adjusted(10, 0, -10, 0)
        if key == "rating":
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            for k in range(5):
                p.setBrush(QColor(theme.SELECT_TEXT if k < (r.rating or 0) else theme.pick("#45454d", "#c4c4cc")))
                p.drawEllipse(QPointF(rect.left() + 5 + k * 13, rect.center().y() + 1), 3.6, 3.6)
            return
        if key == "fav":
            if r.fav:
                p.setFont(theme.icon_font(13))
                p.setPen(QColor(theme.ACCENT))
                p.drawText(o.rect, Qt.AlignCenter, theme.ICONS["heart_on"])
            return
        text = COLUMNS[key][3](r) or ""
        if key == "track" and on:
            p.setFont(theme.icon_font(11))
            p.setPen(c)
            p.drawText(rect, int(Qt.AlignRight | Qt.AlignVCenter), theme.ICONS["pause" if self.page.player.paused or not self.page.player.playing else "play"])
            return
        f = font(12, mono=True) if key in MONO else font(13, QFont.DemiBold if key == "title" and not copy else QFont.Normal)
        p.setFont(f)
        if key in MONO or key in ("album", "genre", "composer"):
            c = QColor(theme.SELECT_TEXT if on else theme.TEXT_DIM)
        if r.error and key == "title":
            c = QColor(theme.TEXT_DIM)
        if key == "title":
            rect = QRectF(rect)
            n = len(m.alts.get(r.id, ()))
            if n:
                pr = pill_rect(QRectF(o.rect))
                draw_pill(p, pr, n, r.id in m.opened)
                rect.setRight(pr.left() - 6)
            if self.page.lib.is_held(r):
                rect.setRight(draw_held(p, rect.right(), rect.top(), rect.height(), QColor(theme.SELECT_TEXT if on else theme.TEXT_DIM)))
            if copy:      # under the song it's a copy of
                p.setPen(QPen(QColor(theme.BORDER), 1))
                x, y = rect.left() + 4, rect.center().y()
                p.drawLine(QPointF(x, rect.top()), QPointF(x, y))
                p.drawLine(QPointF(x, y), QPointF(x + 8, y))
                rect.setLeft(rect.left() + 18)
        p.setPen(c)
        p.drawText(rect, int((Qt.AlignRight if COLUMNS[key][2] else Qt.AlignLeft) | Qt.AlignVCenter), elide(text, f, rect.width()))

    def sizeHint(self, o, ix):
        return QSize(60, 30)


class SongTable(QTableView):
    def __init__(self, page, columns: list[str], name: str):
        super().__init__()
        self.page, self.name = page, name
        self.m = SongModel(page, columns, self)
        self.setModel(self.m)
        self.setItemDelegate(SongDelegate(page, self))
        self.setAccessibleName("Songs")
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setDragEnabled(True)
        self.setSortingEnabled(False)
        self.setMouseTracking(True)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setFrameShape(QTableView.NoFrame)
        self.setTabKeyNavigation(False)
        v = self.verticalHeader()
        v.hide()
        v.setSectionResizeMode(QHeaderView.Fixed)
        v.setDefaultSectionSize(30)
        h = self.horizontalHeader()
        h.setHighlightSections(False)
        h.setSectionsMovable(True)
        h.setSectionsClickable(True)
        h.setSortIndicatorShown(False)
        h.setStretchLastSection(False)
        h.setMinimumSectionSize(30)
        h.sectionClicked.connect(self._sort)
        h.setContextMenuPolicy(Qt.CustomContextMenu)
        h.customContextMenuRequested.connect(lambda at: self.columns_menu(h.mapToGlobal(at)))
        self._tune = QTimer(self, singleShot=True, interval=500, timeout=self._keep)
        h.sectionResized.connect(self._resized)
        h.sectionMoved.connect(lambda *_: self._tune.start())
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.doubleClicked.connect(lambda ix: self._play(ix.row()))
        page.player.songChanged.connect(self.viewport().update)
        page.player.stateChanged.connect(self.viewport().update)
        page.player.ratingChanged.connect(self.m.changed_rows)
        theme.styled(self, lambda: f"QTableView {{ background: {theme.BG}; border: 0; outline: 0; }} QHeaderView::section {{ background: {theme.PANEL_2}; color: {theme.TEXT_DIM}; border: 0;"
                           f" border-bottom: 1px solid {theme.BORDER}; padding: 5px 10px; font-weight: 600; font-size: 12px; }} QHeaderView {{ background: {theme.PANEL_2}; }}")
        self.restore()

    def restore(self):
        h = self.horizontalHeader()
        h.blockSignals(True)
        saved = str(self.page.qs.value(f"music/columns/{self.name}", "") or "")
        widths = {}
        if saved:
            cols = []
            for part in saved.split(","):
                k, _, w = part.partition(":")
                if k in COLUMNS and k not in cols:
                    cols.append(k)
                    if w.isdigit():
                        widths[k] = max(30, min(900, int(w)))
            if "title" in cols:
                self.m.set_columns(cols)
        self._widths = {k: widths.get(k, COLUMNS[k][1]) for k in self.m.cols}
        self._fill()
        h.blockSignals(False)

    _widths: dict = {}
    _filling = False

    def _fill(self):
        """The names get what's left of the width."""
        self._filling = True
        left = self.viewport().width() - sum(self._widths.values())
        wide = [k for k in ("title", "artist", "album") if k in self._widths]
        for i, k in enumerate(self.m.cols):
            self.setColumnWidth(i, self._widths[k] + (int(left * (.5 if k == "title" and len(wide) > 1 else .5 / (len(wide) - 1) if len(wide) > 1 else 1)) if left > 0 and k in wide else 0))
        self._filling = False

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fill()

    def _resized(self, i, old, new):
        if not self._filling and 0 <= i < len(self.m.cols):
            k = self.m.cols[i]
            self._widths[k] = max(30, self._widths.get(k, old) + new - old)
            self._tune.start()

    def _keep(self):
        h = self.horizontalHeader()
        order = sorted(range(len(self.m.cols)), key=h.visualIndex)
        self.page.qs.setValue(f"music/columns/{self.name}", ",".join(f"{self.m.cols[i]}:{self._widths.get(self.m.cols[i], self.columnWidth(i))}" for i in order))

    def columns_menu(self, at: QPoint):
        from PySide6.QtWidgets import QMenu
        m = QMenu(self)
        for k, c in COLUMNS.items():
            a = m.addAction(c[0] if k != "fav" else "Favourite")
            a.setCheckable(True)
            a.setChecked(k in self.m.cols)
            a.setEnabled(k != "title")
            a.triggered.connect(lambda on, k=k: self._toggle_column(k, on))
        m.popup(at)

    def _toggle_column(self, key, on):
        self._keep()
        cols = [x.partition(":")[0] for x in str(self.page.qs.value(f"music/columns/{self.name}", "")).split(",") if x]
        widths = {x.partition(":")[0]: x.partition(":")[2] for x in str(self.page.qs.value(f"music/columns/{self.name}", "")).split(",") if x}
        if on and key not in cols:
            want = list(COLUMNS)
            at = next((i for i, c in enumerate(cols) if want.index(c) > want.index(key)), len(cols))
            cols.insert(at, key)
        elif not on and key in cols:
            cols.remove(key)
        self.page.qs.setValue(f"music/columns/{self.name}", ",".join(f"{c}:{widths.get(c, COLUMNS[c][1])}" for c in cols))
        self.restore()

    def _sort(self, col):
        key, down = self.m.sorted
        self.m.sort(col, Qt.DescendingOrder if key == self.m.cols[col] and not down else Qt.AscendingOrder)
        h = self.horizontalHeader()
        h.setSortIndicatorShown(True)
        h.setSortIndicator(col, Qt.DescendingOrder if self.m.sorted[1] else Qt.AscendingOrder)

    def unsorted(self):
        self.horizontalHeader().setSortIndicatorShown(False)

    def picked(self) -> list[Row]:
        rows = sorted({i.row() for i in self.selectionModel().selectedRows()})
        return [r for r in map(self.m.row, rows) if r is not None]

    def _play(self, at: int):
        rows = self.m.all_rows()
        if rows:
            self.page.play(rows, min(at, len(rows) - 1), chosen=True)

    def _menu(self, at: QPoint):
        rows = self.picked()
        if rows:
            context_menu(self.page, rows, self, self.viewport().mapToGlobal(at), self.extra)

    extra = None

    def _pill_at(self, pos) -> int:
        """The song whose +1 is under the mouse, or 0"""
        ix = self.indexAt(pos)
        if not ix.isValid() or self.m.cols[ix.column()] != "title":
            return 0
        r = self.m.row(ix.row())
        if r is None or not self.m.alts.get(r.id):
            return 0
        return r.id if pill_rect(QRectF(self.visualRect(ix))).adjusted(-3, -4, 3, 4).contains(QPointF(pos)) else 0

    def show_id(self, song: int) -> bool:
        """Chooses a song and scrolls to it, opening the copies it's among; says whether it's here"""
        m = self.m
        if song not in m.ids:
            head = next((h for h, v in m.alts.items() if song in v), 0)
            if not head:
                return False
            m.toggle(head)
        k = m.ids.index(song)
        ix = m.index(k, max(0, m.cols.index("title") if "title" in m.cols else 0))
        self.setCurrentIndex(ix)
        self.selectRow(k)
        self.scrollTo(ix, QAbstractItemView.PositionAtCenter)
        return True

    def toggle_copies(self, head: int):
        shown = self.m.toggle(head)
        k = self.m.ids.index(head) if head in self.m.ids else -1
        if k >= 0:
            self.setCurrentIndex(self.m.index(k, max(0, self.currentIndex().column())))
            if shown:
                self.scrollTo(self.m.index(k + len(self.m.alts.get(head, ())), 0))
        self.viewport().update()

    _skip_release = False

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self._pill_at(e.position().toPoint()):
            e.accept()      # the +1 opens and closes; the selection stays
            return
        super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton and self._pill_at(e.position().toPoint()):
            self._skip_release = True    # a second click on +1, not a song to play
            e.accept()
            return
        super().mouseDoubleClickEvent(e)

    def mouseMoveEvent(self, e):
        self.viewport().setCursor(Qt.PointingHandCursor if self._pill_at(e.position().toPoint()) else Qt.ArrowCursor)
        super().mouseMoveEvent(e)

    def keyPressEvent(self, e):
        cur = self.currentIndex()
        r = self.m.row(cur.row()) if cur.isValid() else None
        if r is not None and e.key() in (Qt.Key_Right, Qt.Key_Left) and not e.modifiers():
            if self.m.alts.get(r.id) and (r.id in self.m.opened) == (e.key() == Qt.Key_Left):
                self.toggle_copies(r.id)      # → shows the copies of a song, ← hides them
                return
            if e.key() == Qt.Key_Left and r.id in self.m.under:
                self.toggle_copies(self.m.under[r.id])
                return
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.currentIndex().isValid():
            self._play(self.currentIndex().row())
        elif Qt.Key_0 <= e.key() <= Qt.Key_5 and e.modifiers() == Qt.ControlModifier | Qt.AltModifier and False:
            pass
        else:
            super().keyPressEvent(e)

    def mouseReleaseEvent(self, e):
        ix = self.indexAt(e.position().toPoint())
        head = self._pill_at(e.position().toPoint()) if e.button() == Qt.LeftButton else 0
        if head:
            if self._skip_release:
                self._skip_release = False
            else:
                self.toggle_copies(head)
            e.accept()
            return
        self._skip_release = False
        if ix.isValid() and e.button() == Qt.LeftButton and not e.modifiers():
            key = self.m.cols[ix.column()]
            r = self.m.row(ix.row())
            x = e.position().x() - self.columnViewportPosition(ix.column()) - 10
            if key == "rating" and r is not None and -6 <= x <= 68:
                k = max(0, min(5, int((x + 2) // 13) + 1)) if x > -2 else 0
                self.page.player.rate([r], 0 if r.rating == k else k)
            elif key == "fav" and r is not None:
                self.page.player.favourite([r], not r.fav)
        super().mouseReleaseEvent(e)


class TrackList(QWidget):
    """The songs of one album, in one or two columns, as tall as they are."""

    def __init__(self, page, columns: int = 2, clear: bool = False):
        super().__init__()
        self.page, self.most, self.clear = page, columns, clear
        self.rows: list[Row] = []
        self.cur = -1
        self.hover = -1
        self.sel: set[int] = set()
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName("Songs of the album")
        page.player.songChanged.connect(self.update)
        page.player.stateChanged.connect(self.update)
        page.player.ratingChanged.connect(self.update)
        self.rh = 28
        self.heads: list[Row] = []        # one line per song
        self.alts: dict[int, list[Row]] = {}   # its copies, by the song shown
        self.opened: set[int] = set()     # the songs whose copies are shown under them
        self.under: dict[int, int] = {}   # a copy shown → the song it's under
        self._pills: dict = {}

    grew = None          # () -> None: the list has grown or shrunk (copies opened or closed)

    def set(self, rows: list[Row]):
        """A song that's here more than once 1:1 is one line, its copies under it once its +1 is clicked"""
        self.cur, self.hover, self.sel = -1, -1, set()
        by = {r.id: r for r in rows}
        ids, alts = self.page.lib.one_each([r.id for r in rows])
        if len(ids) + sum(map(len, alts.values())) != len(rows) or any(i not in by for i in ids):
            ids, alts = [r.id for r in rows], {}      # rows without ids, or the same song twice: as they are
        self.heads = [by[i] for i in ids] if alts else list(rows)
        self.alts = {h: [by[a] for a in v] for h, v in alts.items()}
        self.opened: set[int] = set()
        self._lay()
        self._discs = len({r.disc or 1 for r in rows}) > 1
        self._fit()
        self.update()

    def _lay(self):
        rows, under = [], {}
        for h in self.heads:
            rows.append(h)
            if h.id in self.opened:
                for a in self.alts.get(h.id, ()):
                    rows.append(a)
                    under[a.id] = h.id
        self.rows, self.under = rows, under

    def toggle(self, head: int):
        """Shows a song's copies under it, or hides them"""
        if not self.alts.get(head):
            return
        (self.opened.discard if head in self.opened else self.opened.add)(head)
        self._lay()
        k = next((i for i, r in enumerate(self.rows) if r.id == head), -1)
        self.cur, self.sel = k, ({k} if k >= 0 else set())
        self._fit()
        self.updateGeometry()
        self.update()
        if self.grew is not None:
            self.grew()

    _discs = False

    def cols(self) -> int:
        return max(1, min(self.most, self.width() // 250, (len(self.rows) + 2) // 3))

    _came = -9.0

    def appear(self):
        """The songs come in one after the other."""
        from .. import access
        if not access.calm():
            self._came = time.perf_counter()
            if not hasattr(self, "_coming"):
                self._coming = QTimer(self, interval=16, timeout=self._come)
            self._coming.start()

    def _come(self):
        if time.perf_counter() - self._came > .6 + .035 * min(40, len(self.rows)):
            self._coming.stop()
        self.update()

    def _fit(self):
        n = self.cols()
        self.setMinimumHeight(((len(self.rows) + n - 1) // n) * self.rh)

    def resizeEvent(self, e):
        self._fit()

    def sizeHint(self):
        return QSize(300, self.minimumHeight())

    def _rect(self, i: int) -> QRectF:
        n = self.cols()
        per = max(1, (len(self.rows) + n - 1) // n)
        w = (self.width() - (n - 1) * 22) / n
        return QRectF(i // per * (w + 22), i % per * self.rh, w, self.rh - 1)

    def _hit(self, p) -> int:
        return next((i for i in range(len(self.rows)) if self._rect(i).contains(p)), -1)

    def mouseMoveEvent(self, e):
        h = self._hit(e.position())
        if h != self.hover:
            self.hover = h
            self.update()

    def leaveEvent(self, e):
        self.hover = -1
        self.update()

    def mark(self, song: int) -> int:
        """Chooses a song in the list, opening the copies it's among; says which line it is, -1 if it isn't here"""
        find = lambda: next((i for i, r in enumerate(self.rows) if r.id == song), -1)
        k = find()
        if k < 0:
            head = next((h for h, v in self.alts.items() if any(a.id == song for a in v)), 0)
            if head:
                self.toggle(head)
                k = find()
        if k >= 0:
            self.cur, self.sel = k, {k}
            self.update()
        return k

    def _pill(self, p) -> int:
        """The song whose +1 is at p, or 0"""
        return next((h for h, r in self._pills.items() if r.adjusted(-3, -4, 3, 4).contains(p)), 0)

    def mousePressEvent(self, e):
        head = self._pill(e.position()) if e.button() == Qt.LeftButton else 0
        if head:
            self.toggle(head)
            return
        i = self._hit(e.position())
        if i < 0:
            self.sel = set()
        elif e.button() == Qt.RightButton and i in self.sel:
            pass
        elif e.modifiers() & Qt.ControlModifier:
            self.sel ^= {i}
        elif e.modifiers() & Qt.ShiftModifier and self.cur >= 0:
            self.sel = set(range(min(i, self.cur), max(i, self.cur) + 1))
        else:
            self.sel = {i}
        if i >= 0 and not e.modifiers() & Qt.ShiftModifier:
            self.cur = i
        self.update()
        if e.button() == Qt.RightButton and self.sel:
            context_menu(self.page, [self.rows[k] for k in sorted(self.sel)], self, e.globalPosition().toPoint())

    def mouseDoubleClickEvent(self, e):
        if self._pill(e.position()):
            return
        i = self._hit(e.position())
        if i >= 0 and e.button() == Qt.LeftButton:
            self.page.play(self.rows, i, chosen=True)

    def keyPressEvent(self, e):
        n = len(self.rows)
        if not n:
            return super().keyPressEvent(e)
        per = max(1, (n + self.cols() - 1) // self.cols())
        step = {Qt.Key_Down: 1, Qt.Key_Up: -1, Qt.Key_Right: per, Qt.Key_Left: -per}.get(e.key())
        if step is not None:
            k = max(0, self.cur) + (step if self.cur >= 0 else 0)
            if 0 <= k < n:
                self.cur, self.sel = k, {k}
                from .. import access
                access.announce(self, f"{self.rows[k].title}, {clock(self.rows[k].duration)}")
                self.update()
                return
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.cur >= 0:
            self.page.play(self.rows, self.cur, chosen=True)
            return
        elif e.key() == Qt.Key_Space and self.cur >= 0:      # opens or closes the copies of a song
            r = self.rows[self.cur]
            if self.alts.get(r.id) or r.id in self.under:
                self.toggle(self.under.get(r.id, r.id))
                return
        super().keyPressEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        now = self.page.player.now()
        f, fm = font(13), font(12, mono=True)
        dim = QColor("#b9bdd0" if self.clear else theme.TEXT_DIM)
        self._pills = {}
        held = self.page.lib.held()
        for i, r in enumerate(self.rows):
            q = self._rect(i)
            if not q.intersects(QRectF(e.rect())):
                continue
            k = min(1.0, max(0.0, (time.perf_counter() - self._came - .18 - .035 * i) / .3)) if self._came > 0 else 1.0
            p.setOpacity(k)
            q.translate((1 - k) ** 2 * 46, 0)
            on = now is not None and now.path == r.path and now.sub == r.sub
            tint = 255 if self.clear or theme.dark() else 0
            bg = QColor(theme.SELECT) if on else QColor(tint, tint, tint, 26 if tint else 18) if i in self.sel else QColor(tint, tint, tint, 12 if tint else 10) if i == self.hover else None
            if bg is not None:
                p.setPen(Qt.NoPen)
                p.setBrush(bg)
                p.drawRoundedRect(q, 3, 3)
            if i == self.cur and self.hasFocus():
                p.setPen(QPen(QColor(theme.ACCENT), 1))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(q.adjusted(.5, .5, -.5, -.5), 3, 3)
            c = QColor(theme.SELECT_TEXT) if on else QColor("#f0f1f7" if self.clear else theme.TEXT)
            d = QColor(theme.SELECT_TEXT) if on else dim
            p.setPen(d)
            if on:
                p.setFont(theme.icon_font(11))
                p.drawText(QRectF(q.left(), q.top(), 32, q.height()), int(Qt.AlignRight | Qt.AlignVCenter), theme.ICONS["pause" if self.page.player.paused or not self.page.player.playing else "play"])
            else:
                p.setFont(fm)
                p.drawText(QRectF(q.left(), q.top(), 32, q.height()), int(Qt.AlignRight | Qt.AlignVCenter), (f"{r.disc}." if self._discs else "") + str(r.track or i + 1))
            p.setFont(fm)
            t = clock(r.duration)
            tw = QFontMetricsF(fm).horizontalAdvance(t)
            p.drawText(QRectF(q.right() - 8 - tw, q.top(), tw + 2, q.height()), int(Qt.AlignVCenter), t)
            x1 = q.right() - 18 - tw
            if r.fav:
                p.setFont(theme.icon_font(11))
                p.setPen(QColor(theme.ACCENT))
                p.drawText(QRectF(x1 - 16, q.top(), 16, q.height()), Qt.AlignCenter, theme.ICONS["heart_on"])
                x1 -= 20
            n = len(self.alts.get(r.id, ()))
            if n:
                pr = QRectF(x1 - PILL_W, q.center().y() - 9, PILL_W, 18)
                draw_pill(p, pr, n, r.id in self.opened)
                self._pills[r.id] = pr
                x1 -= PILL_W + 6
            if held and (os.path.normcase(r.path), r.sub or 0) in held:
                x1 = draw_held(p, x1, q.top(), q.height(), d)
            left = q.left() + 44
            if r.id in self.under:     # a copy, under the song
                p.setPen(QPen(QColor(theme.BORDER), 1))
                p.drawLine(QPointF(left + 4, q.top()), QPointF(left + 4, q.center().y()))
                p.drawLine(QPointF(left + 4, q.center().y()), QPointF(left + 12, q.center().y()))
                left += 18
                c = d
            p.setFont(f)
            p.setPen(c)
            p.drawText(QRectF(left, q.top(), x1 - left, q.height()), int(Qt.AlignVCenter), elide(r.title, f, x1 - left))


class AlbumGrid(QAbstractScrollArea):
    """Covers in rows; the chosen album opens below its row. Draws only what's on screen."""
    chosen = Signal(int)          # an album's id, 0: none
    played = Signal(int)
    menuWanted = Signal(int, QPoint)

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.items: list[tuple] = []       # (id, title, artist, year, cover, ...)
        self.at = self.hover = -1
        self.opened = -1
        self.panel: QWidget | None = None
        self.cover = int(page.qs.value("music/cover", 150, type=int))
        self.cover = max(90, min(300, self.cover))
        self._drawn: dict[tuple, object] = {}
        self.setFrameShape(QAbstractScrollArea.NoFrame)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Albums")
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.viewport().setMouseTracking(True)
        self.viewport().setAutoFillBackground(False)
        self.verticalScrollBar().valueChanged.connect(self._place)
        page.covers.ready.connect(lambda _n: self.viewport().update())
        page.player.songChanged.connect(self.viewport().update)

    GAP, TEXT_H, PAD = 16, 46, 20

    def set_items(self, items: list[tuple], keep: bool = True):
        old = self.items[self.opened][0] if 0 <= self.opened < len(self.items) else 0
        cur = self.items[self.at][0] if 0 <= self.at < len(self.items) else 0
        self.items = items
        ids = {x[0]: i for i, x in enumerate(items)}
        self.opened = ids.get(old, -1) if keep else -1
        self.at = ids.get(cur, -1) if keep else -1
        self.hover = -1
        if self.opened < 0 and self.panel is not None:
            self.panel.hide()
        self._geometry()
        if not keep:
            self.verticalScrollBar().setValue(0)
        self.viewport().update()

    def set_panel(self, w: QWidget):
        self.panel = w
        w.setParent(self.viewport())
        w.hide()

    def set_cover(self, px: int):
        self.cover = max(90, min(300, px))
        self.page.qs.setValue("music/cover", self.cover)
        self._geometry()
        self.viewport().update()

    # ---- where things are
    def _cols(self) -> int:
        return max(1, int((self.viewport().width() - 2 * self.PAD + self.GAP) // (self.cover + self.GAP)))

    def _w(self) -> float:
        n = self._cols()
        return (self.viewport().width() - 2 * self.PAD - (n - 1) * self.GAP) / n

    def _row_h(self) -> float:
        return self._w() + self.TEXT_H + 14

    def _panel_h(self) -> float:
        if self.panel is None or self.opened < 0:
            return 0.0
        return self.panel.heightForWidth(self.viewport().width() - 2 * self.PAD) + 14.0

    def _y(self, row: int) -> float:
        y = 4 + row * self._row_h()
        if self.opened >= 0 and row > self.opened // self._cols():
            y += self._panel_h()
        return y

    def rect_of(self, i: int) -> QRectF:
        n, w = self._cols(), self._w()
        return QRectF(self.PAD + i % n * (w + self.GAP), self._y(i // n) - self.verticalScrollBar().value(), w, w + self.TEXT_H)

    def _geometry(self):
        n = self._cols()
        rows = (len(self.items) + n - 1) // n
        total = self._y(rows) + 8 if rows else 0
        if self.opened >= 0 and rows and self.opened // n == rows - 1:
            total += self._panel_h()
        sb = self.verticalScrollBar()
        sb.setRange(0, max(0, int(total - self.viewport().height())))
        sb.setPageStep(self.viewport().height())
        sb.setSingleStep(40)
        self._place()

    def _place(self, *_):
        if self.panel is not None and self.opened >= 0:
            row = self.opened // self._cols()
            y = self._y(row) + self._row_h() - 6 - self.verticalScrollBar().value()
            self.panel.setGeometry(self.PAD, int(y), int(self.viewport().width() - 2 * self.PAD), int(self._panel_h() - 14))
            self.panel.show()
        self.viewport().update()

    def resizeEvent(self, e):
        self._geometry()

    def open(self, i: int):
        if i == self.opened or not 0 <= i < len(self.items):
            self.opened = -1
            if self.panel is not None:
                self.panel.hide()
            self.chosen.emit(0)
        else:
            self.opened = self.at = i
            self.chosen.emit(self.items[i][0])
        self._geometry()
        if self.opened >= 0:
            self.show_item(self.opened, True)

    def open_id(self, album: int):
        """Opens an album that's shown. Says whether it is."""
        i = next((k for k, x in enumerate(self.items) if x[0] == album), -1)
        if i >= 0 and i != self.opened:
            self.open(i)
        return i >= 0

    def show_item(self, i: int, with_panel: bool = False):
        r = self.rect_of(i)
        top, bottom = r.top(), r.bottom() + (self._panel_h() + 8 if with_panel else 8)
        sb = self.verticalScrollBar()
        if bottom > self.viewport().height():
            sb.setValue(int(sb.value() + min(bottom - self.viewport().height(), top - 4)))
        elif top < 0:
            sb.setValue(int(sb.value() + top - 4))

    # ---- mouse and keys
    def _hit(self, p) -> int:
        n = self._cols()
        y = p.y() + self.verticalScrollBar().value()
        for row in (int((y - 4) // self._row_h()), int((y - 4 - self._panel_h()) // self._row_h())):
            for c in range(n):
                i = row * n + c
                if 0 <= i < len(self.items) and self.rect_of(i).contains(QPointF(p)):
                    return i
        return -1

    def _on_play(self, i: int, p) -> bool:
        r = self.rect_of(i)
        c = QPointF(r.left() + r.width() - 24, r.top() + r.width() - 24)
        return (QPointF(p) - c).manhattanLength() < 24

    def mouseMoveEvent(self, e):
        h = self._hit(e.position())
        if h != self.hover:
            self.hover = h
            self.viewport().setCursor(Qt.PointingHandCursor if h >= 0 else Qt.ArrowCursor)
            self.viewport().update()
        if e.buttons() & Qt.LeftButton and self._press is not None and (e.position() - self._press[0]).manhattanLength() > 14:
            i, self._press = self._press[1], None
            rows = self.page.lib.album_songs(self.items[i][0])
            m = QMimeData()
            m.setUrls([QUrl.fromLocalFile(r.path) for r in rows])
            d = QDrag(self)
            d.setMimeData(m)
            d.exec(Qt.CopyAction)

    _press = None

    def leaveEvent(self, e):
        self.hover = -1
        self.viewport().update()

    def mousePressEvent(self, e):
        i = self._hit(e.position())
        self._press = (e.position(), i) if i >= 0 and e.button() == Qt.LeftButton else None
        if e.button() == Qt.RightButton and i >= 0:
            self.at = i
            self.viewport().update()
            self.menuWanted.emit(self.items[i][0], e.globalPosition().toPoint())

    def mouseReleaseEvent(self, e):
        p, self._press = self._press, None
        i = self._hit(e.position())
        if p is not None and p[1] == i and e.button() == Qt.LeftButton:
            if self._on_play(i, e.position()):
                self.at = i
                self.played.emit(self.items[i][0])
            else:
                self.open(i)

    def mouseDoubleClickEvent(self, e):
        i = self._hit(e.position())
        if i >= 0 and e.button() == Qt.LeftButton:
            if self.opened != i:
                self.open(i)
            self.played.emit(self.items[i][0])

    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:
            self.set_cover(self.cover + (12 if e.angleDelta().y() > 0 else -12))
        else:
            super().wheelEvent(e)

    def keyPressEvent(self, e):
        n, cols = len(self.items), self._cols()
        k = e.key()
        step = {Qt.Key_Right: 1, Qt.Key_Left: -1, Qt.Key_Down: cols, Qt.Key_Up: -cols, Qt.Key_PageDown: cols * 3, Qt.Key_PageUp: -cols * 3}.get(k)
        if n and (step is not None or k in (Qt.Key_Home, Qt.Key_End)):
            at = 0 if k == Qt.Key_Home else n - 1 if k == Qt.Key_End else max(0, min(n - 1, self.at + step)) if self.at >= 0 else 0
            self.at = at
            self.show_item(at)
            from .. import access
            x = self.items[at]
            access.announce(self, f"{x[1]}, {x[2]}")
            self.viewport().update()
        elif k in (Qt.Key_Return, Qt.Key_Enter) and 0 <= self.at < n:
            (self.played.emit(self.items[self.at][0]) if e.modifiers() & Qt.ControlModifier else self.open(self.at))
        elif k == Qt.Key_Menu and 0 <= self.at < n:
            self.menuWanted.emit(self.items[self.at][0], self.viewport().mapToGlobal(self.rect_of(self.at).center().toPoint()))
        else:
            super().keyPressEvent(e)

    # ---- drawing
    def paintEvent(self, e):
        p = QPainter(self.viewport())
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        if not self.items:
            return
        n = self._cols()
        v = self.verticalScrollBar().value()
        lo = max(0, int((v - self._panel_h()) // self._row_h()) - 1) * n
        hi = min(len(self.items), (int((v + self.viewport().height()) // self._row_h()) + 1) * n)
        bold, small = font(13, QFont.DemiBold), font(12.5)
        now = self.page.player.now()
        size = 360
        for i in range(lo, hi):
            r = self.rect_of(i)
            if r.bottom() < -20 or r.top() > self.viewport().height() + 20:
                continue
            a = self.items[i]
            c = QRectF(r.left(), r.top(), r.width(), r.width())
            if i == self.at and self.hasFocus() or i == self.opened:
                p.setPen(QPen(QColor(theme.ACCENT), 2))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(c.adjusted(-3, -3, 3, 3), 6, 6)
            path = QPainterPath()
            path.addRoundedRect(c, 4, 4)
            p.save()
            p.setClipPath(path)
            pm = self.page.covers.get(a[4], size)
            if pm is None:
                key = (a[1], a[2])
                pm = self._drawn.get(key)
                if pm is None:
                    if len(self._drawn) > 300:
                        self._drawn.clear()
                    pm = self._drawn[key] = drawn(a[1], a[2], 240)
            p.drawPixmap(c, pm, QRectF(pm.rect()))
            if i == self.hover:
                p.fillRect(c, QColor(0, 0, 0, 60))
            p.restore()
            if i == self.hover:
                q = QPointF(c.right() - 24, c.bottom() - 24)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(theme.ACCENT))
                p.drawEllipse(q, 17, 17)
                p.setPen(QColor("#141414"))
                p.setFont(theme.icon_font(15))
                p.drawText(QRectF(q.x() - 15, q.y() - 17, 33, 34), Qt.AlignCenter, theme.ICONS["play"])
            on = now is not None and now.album_id == a[0]
            p.setFont(bold)
            p.setPen(QColor(theme.SELECT_TEXT if on else theme.TEXT))
            p.drawText(QRectF(c.left(), c.bottom() + 6, c.width(), 18), int(Qt.AlignVCenter), elide(a[1], bold, c.width()))
            p.setFont(small)
            p.setPen(QColor(theme.TEXT_DIM))
            t = a[2] + (f", {a[3]}" if a[3] and a[2] else str(a[3] or ""))
            p.drawText(QRectF(c.left(), c.bottom() + 24, c.width(), 18), int(Qt.AlignVCenter), elide(t, small, c.width()))


def describe(album: tuple) -> str:
    """Who, when, what kind"""
    return ", ".join(x for x in (album[2], str(album[3]) if album[3] else "", album[7]) if x)


__all__ = ["SongTable", "SongModel", "TrackList", "AlbumGrid", "describe", "count", "QApplication"]
