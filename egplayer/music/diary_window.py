"""The listening diary (Ctrl+Shift+Y): a day, a week, a month or a year of what was listened to, and the year in review. Kept on
this PC only (diary.py works it out from the library's plays)."""
from __future__ import annotations

import datetime as dt
import html
import math

from PySide6.QtCore import QLocale, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
                               QPushButton, QScrollArea, QToolTip, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from .. import paths, theme
from . import diary
from .ui import font

HISTORY = 500   # plays listed at most


class Bars(QWidget):
    """Time listened, a bar for each part of the period: the time on a few hairlines at the left, the most listened labelled, the
    rest when the pointer is over a bar (and all of it in the accessible description)."""

    def __init__(self, title: str):
        super().__init__()
        self.title = title
        self.data: list[tuple[str, float]] = []
        self.names: list[str] = []
        self.setMinimumHeight(150)
        self.setMouseTracking(True)
        self._hover = -1

    def set_data(self, data: list[tuple[str, float]], names: list[str] | None = None):
        self.data, self.names = data, names or [k for k, _ in data]
        self.setAccessibleName(self.title)
        self.setAccessibleDescription("; ".join(f"{n}: {diary.clock(v)}" for n, v in zip(self.names, (v for _, v in data)) if v) or
                                      "Nothing listened to")
        self.update()

    def _ticks(self, top: float) -> list[float]:
        steps = [60 * m for m in (1, 2, 5, 10, 15, 30, 60, 120, 180, 300, 600, 1200, 3000, 6000)]
        step = next((s for s in steps if top / s <= 3), steps[-1])
        return [step * k for k in range(1, int(top // step) + 1)]

    def _geometry(self):
        fm = QFontMetricsF(font(11))
        left = fm.horizontalAdvance("10 h 00") + 8
        plot = QRectF(left, 16, max(10.0, self.width() - left - 4), max(10.0, self.height() - 16 - fm.height() - 8))
        n = max(1, len(self.data))
        slot = plot.width() / n
        bar = min(24.0, max(2.0, slot - 2))
        return plot, slot, bar, fm

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pal = self.palette()
        text, dim = pal.text().color(), QColor(theme.TEXT_DIM)
        grid = QColor(pal.mid().color())
        grid.setAlpha(110)
        plot, slot, bar, fm = self._geometry()
        top = max((v for _, v in self.data), default=0.0)
        p.setFont(font(11))
        if top <= 0:
            p.setPen(dim)
            p.drawText(plot, Qt.AlignCenter, "Nothing listened to")
            return
        ticks = self._ticks(top)
        scale = max(top, ticks[-1] if ticks else top) * 1.08
        y = lambda v: plot.bottom() - plot.height() * v / scale
        for t in ticks:
            p.setPen(QPen(grid, 1))
            p.drawLine(QPointF(plot.left(), y(t)), QPointF(plot.right(), y(t)))
            p.setPen(dim)
            p.drawText(QRectF(0, y(t) - fm.height() / 2, plot.left() - 6, fm.height()), Qt.AlignRight | Qt.AlignVCenter,
                       diary.clock(t).replace(" min", "m").replace(" h", "h"))
        p.setPen(QPen(grid, 1))
        p.drawLine(QPointF(plot.left(), plot.bottom()), QPointF(plot.right(), plot.bottom()))
        accent = QColor(theme.ACCENT)
        most = max(range(len(self.data)), key=lambda i: self.data[i][1])
        every = max(1, math.ceil(fm.horizontalAdvance("Sep") * 1.6 / slot))
        for i, (k, v) in enumerate(self.data):
            cx = plot.left() + slot * (i + .5)
            if v > 0:
                h = max(2.0, plot.bottom() - y(v))
                r = QRectF(cx - bar / 2, plot.bottom() - h, bar, h)
                path = QPainterPath()
                rad = min(4.0, bar / 2, h)
                path.moveTo(r.left(), r.bottom())
                path.lineTo(r.left(), r.top() + rad)
                path.quadTo(r.left(), r.top(), r.left() + rad, r.top())
                path.lineTo(r.right() - rad, r.top())
                path.quadTo(r.right(), r.top(), r.right(), r.top() + rad)
                path.lineTo(r.right(), r.bottom())
                path.closeSubpath()
                c = QColor(accent)
                if self._hover >= 0 and i != self._hover:
                    c.setAlpha(150)
                p.fillPath(path, c)
                if i == most:
                    p.setPen(text)
                    p.drawText(QRectF(cx - 60, r.top() - fm.height() - 2, 120, fm.height()), Qt.AlignHCenter | Qt.AlignBottom,
                               diary.clock(v))
            if i % every == 0:
                p.setPen(dim)
                p.drawText(QRectF(cx - slot * every / 2, plot.bottom() + 4, slot * every, fm.height()), Qt.AlignHCenter | Qt.AlignTop, k)

    def mouseMoveEvent(self, e):
        plot, slot, _bar, _fm = self._geometry()
        x = e.position().x()
        i = int((x - plot.left()) // slot) if plot.left() <= x <= plot.right() else -1
        i = i if 0 <= i < len(self.data) else -1
        if i != self._hover:
            self._hover = i
            self.update()
        if i >= 0:
            QToolTip.showText(e.globalPosition().toPoint(), f"{self.names[i]}: {diary.clock(self.data[i][1])}", self)
        else:
            QToolTip.hideText()

    def leaveEvent(self, e):
        self._hover = -1
        self.update()


def _tree(headers: list[str], stretch: int = 0) -> QTreeWidget:
    t = QTreeWidget()
    t.setHeaderLabels(headers)
    t.setRootIsDecorated(False)
    t.setUniformRowHeights(True)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setAlternatingRowColors(False)
    h = t.header()
    h.setStretchLastSection(False)
    for i in range(len(headers)):
        h.setSectionResizeMode(i, QHeaderView.Stretch if i == stretch else QHeaderView.ResizeToContents)
    return t


class DiaryWindow(QWidget):
    def __init__(self, page):
        super().__init__(None, Qt.Window)
        self.page = page
        self.setWindowTitle(f"Listening diary — {paths.APP_NAME}")
        self.setAccessibleName("Listening diary")
        self.quitting = False
        self.resize(860, 900)
        self.kind = str(page.qs.value("music/diary_kind", "week"))
        self.kind = self.kind if self.kind in diary.KINDS else "week"
        self.day = dt.date.today()
        fd = QLocale().firstDayOfWeek()
        self.week_starts = (int(fd.value) if hasattr(fd, "value") else int(fd)) - 1
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 12)
        lay.setSpacing(8)
        head = QHBoxLayout()
        title = QLabel("Listening diary")
        title.setFont(font(16, QFont.DemiBold))
        head.addWidget(title)
        head.addSpacing(16)
        self.kinds = QButtonGroup(self)
        for k, text, key in (("day", "Day", "1"), ("week", "Week", "2"), ("month", "Month", "3"), ("year", "Year", "4")):
            b = QPushButton(text)
            b.setObjectName("segment")   # the theme's look for one of a few, chosen
            b.setCheckable(True)
            b.setAutoDefault(False)
            b.setChecked(k == self.kind)
            b.setToolTip(f"{text} ({key})")
            b.clicked.connect(lambda _=False, k=k: self.set_kind(k))
            QShortcut(QKeySequence(key), self, activated=b.click)
            self.kinds.addButton(b)
            head.addWidget(b)
        head.addStretch(1)
        self.back = QPushButton("◀")
        self.back.setAccessibleName("Before")
        self.back.setToolTip("Before (Left)")
        self.back.setAutoDefault(False)
        self.back.clicked.connect(lambda: self.move_by(-1))
        self.when = QLabel("")
        self.when.setFont(font(14, QFont.DemiBold))
        self.when.setAlignment(Qt.AlignCenter)
        self.when.setMinimumWidth(220)
        self.on = QPushButton("▶")
        self.on.setAccessibleName("After")
        self.on.setToolTip("After (Right)")
        self.on.setAutoDefault(False)
        self.on.clicked.connect(lambda: self.move_by(1))
        self.now_b = QPushButton("Now")
        self.now_b.setAutoDefault(False)
        self.now_b.setToolTip("Back to today (Home)")
        self.now_b.clicked.connect(self.to_now)
        for w in (self.back, self.when, self.on, self.now_b):
            head.addWidget(w)
        QShortcut(QKeySequence(Qt.Key_Left), self, activated=lambda: self.move_by(-1))
        QShortcut(QKeySequence(Qt.Key_Right), self, activated=lambda: self.move_by(1))
        QShortcut(QKeySequence(Qt.Key_Home), self, activated=self.to_now)
        QShortcut(QKeySequence(Qt.Key_F5), self, activated=self.refresh)
        lay.addLayout(head)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.NoFrame)
        body = QWidget()
        self.body = QVBoxLayout(body)
        self.body.setContentsMargins(0, 4, 8, 4)
        self.body.setSpacing(10)
        self.scroll.setWidget(body)
        lay.addWidget(self.scroll, 1)
        # the numbers
        self.tiles = QGridLayout()
        self.tiles.setHorizontalSpacing(24)
        self.tile: dict[str, QLabel] = {}
        for col, (key, name) in enumerate((("time", "Time listened"), ("plays", "Plays"), ("songs", "Songs"), ("artists", "Artists"),
                                           ("new", "New to you"))):
            v = QLabel("–")
            v.setFont(font(24, QFont.DemiBold))
            n = QLabel(name)
            n.setProperty("dim", True)
            v.setAccessibleName(name)
            self.tile[key] = v
            self.tiles.addWidget(v, 0, col)
            self.tiles.addWidget(n, 1, col)
        self.body.addLayout(self.tiles)
        # the year in review
        self.review = QLabel("")
        self.review.setWordWrap(True)
        self.review.setTextFormat(Qt.RichText)
        self.review.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.body.addWidget(self.review)
        # when
        self.by_title = self._section("")
        self.bars = Bars("Time listened")
        self.body.addWidget(self.bars)
        self.hours_title = self._section("Hours of the day")
        self.hours = Bars("Hours of the day")
        self.body.addWidget(self.hours)
        # the most listened to
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(4)
        self.top_songs = _tree(["Song", "Artist", "Plays", "Time"])
        self.top_artists = _tree(["Artist", "Plays", "Time"])
        self.top_albums = _tree(["Album", "Artist", "Plays", "Time"])
        self.top_genres = _tree(["Genre", "Plays", "Time"])
        for i, (name, t) in enumerate((("Songs most played", self.top_songs), ("Artists", self.top_artists), ("Albums", self.top_albums),
                                       ("Genres", self.top_genres))):
            lab = QLabel(name)
            lab.setFont(font(13, QFont.DemiBold))
            t.setAccessibleName(name)
            t.setMinimumHeight(250)
            grid.addWidget(lab, (i // 2) * 2, i % 2)
            grid.addWidget(t, (i // 2) * 2 + 1, i % 2)
        self.body.addLayout(grid)
        self.top_songs.itemActivated.connect(lambda it, _c: self._play(it))
        self.top_artists.itemActivated.connect(lambda it, _c: self._go("artist", it.data(0, Qt.UserRole)))
        self.top_albums.itemActivated.connect(lambda it, _c: self._go("album", it.data(0, Qt.UserRole)))
        # the plays
        self.history_title = self._section("Played")
        self.history = _tree(["When", "Song", "Artist", "Album", "Listened"], 1)
        self.history.setAccessibleName("Played")
        self.history.setMinimumHeight(320)
        self.history.itemActivated.connect(lambda it, _c: self._play(it))
        self.body.addWidget(self.history)
        foot = QHBoxLayout()
        note = QLabel("Kept on this PC only: nothing is sent anywhere. A song counts once half of it, or four minutes, was heard. "
                      "Enter or a double click plays a song.")
        note.setProperty("dim", True)
        note.setWordWrap(True)
        foot.addWidget(note, 1)
        self.forget = QPushButton("Forget this…")
        self.forget.setAutoDefault(False)
        self.forget.clicked.connect(self._forget)
        foot.addWidget(self.forget)
        lay.addLayout(foot)
        self.summary: diary.Summary | None = None
        self._later = QTimer(self, singleShot=True, interval=1500, timeout=self.refresh)
        page.player.songChanged.connect(lambda: self._later.start() if self.isVisible() else None)

    def _section(self, text: str) -> QLabel:
        lab = QLabel(text)
        lab.setFont(font(13, QFont.DemiBold))
        self.body.addWidget(lab)
        return lab

    # ---- moving about
    def set_kind(self, kind: str):
        self.kind = kind
        self.page.qs.setValue("music/diary_kind", kind)
        for b in self.kinds.buttons():
            b.setChecked(b.text().lower() == kind)
        self.refresh()

    def move_by(self, n: int):
        nxt = diary.step(self.kind, self.day, n, self.week_starts)
        if n > 0 and nxt > dt.date.today():
            return
        self.day = nxt
        self.refresh()

    def to_now(self):
        self.day = dt.date.today()
        self.refresh()

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()

    def closeEvent(self, e):
        e.accept()

    # ---- what's shown
    def refresh(self):
        try:
            s = self.summary = diary.summary(self.page.lib.db, self.kind, self.day, self.week_starts)
        except Exception as ex:  # noqa: BLE001: the library is being written just now
            self.when.setText(f"Couldn't be read ({type(ex).__name__})")
            return
        self.when.setText(s.label)
        self.on.setEnabled(diary.step(self.kind, self.day, 1, self.week_starts) <= dt.date.today())
        self.now_b.setEnabled(not (s.start <= dt.date.today() < s.end))
        self.forget.setText({"day": "Forget this day…", "week": "Forget this week…", "month": "Forget this month…",
                             "year": "Forget this year…"}[self.kind])
        self.forget.setEnabled(bool(s))
        self.tile["time"].setText(diary.clock(s.seconds) if s else "–")
        self.tile["plays"].setText(f"{len(s.plays):,}")
        self.tile["songs"].setText(f"{s.songs:,}")
        self.tile["artists"].setText(f"{s.artists:,}")
        self.tile["new"].setText(f"{len(s.new):,}")
        self.review.setText(self._review(s))
        self.review.setVisible(bool(self.review.text()))
        self.by_title.setText(s.by_title)
        names = None
        if self.kind == "day":
            names = [f"{int(k):02d}:00–{int(k) + 1:02d}:00" for k, _ in s.by]
        elif self.kind == "month":
            names = [f"{int(k)} {diary.MONTHS[s.start.month - 1]}" for k, _ in s.by]
        elif self.kind == "year":
            names = [f"{m} {s.start.year}" for m in diary.MONTHS]
        self.bars.title = s.by_title
        self.bars.set_data(s.by, names)
        self.hours_title.setVisible(self.kind != "day")
        self.hours.setVisible(self.kind != "day")
        self.hours.set_data([(str(h), v) for h, v in enumerate(s.hours)], [f"{h:02d}:00–{h + 1:02d}:00" for h in range(24)])
        self._fill_tops(s)
        self._fill_history(s)

    def _review(self, s: diary.Summary) -> str:
        if self.kind != "year" or not s:
            return ""
        e = html.escape
        lines = [f"<span style='font-size:18px; font-weight:600'>{s.start.year} in music</span>"]
        if s.top_songs:
            p, n, _ = s.top_songs[0]
            lines.append(f"Most played: <b>{e(p.title)}</b>" + (f" by {e(p.artist)}" if p.artist else "") + ", "
                         + {1: "once", 2: "twice"}.get(n, f"{n:,} times"))
        if s.top_artists:
            lines.append(f"Most listened to: <b>{e(s.top_artists[0][0])}</b>, {diary.clock(s.top_artists[0][2])}")
        if s.top_albums:
            lines.append(f"The album: <b>{e(s.top_albums[0][0])}</b>" + (f" by {e(s.top_albums[0][1])}" if s.top_albums[0][1] else ""))
        if s.best_day:
            d, secs = s.best_day
            lines.append(f"The day with the most: {diary.DAYS[d.weekday()]} {d.day} {diary.MONTHS[d.month - 1]}, {diary.clock(secs)}")
        lines.append(f"Music on {s.days_with_music:,} of {s.days:,} {'day' if s.days == 1 else 'days'}; "
                     + ("never two days in a row" if s.longest_run < 2 else f"{s.longest_run:,} days in a row at the most"))
        hour = max(range(24), key=lambda h: s.hours[h])
        lines.append(f"Most often at {hour:02d}:00–{hour + 1:02d}:00")
        if s.new:
            lines.append(f"{len(s.new):,} {'song' if len(s.new) == 1 else 'songs'} heard for the first time, the first of them "
                         f"<b>{e(s.new[0].title)}</b>")
        return "<br>".join(lines)

    def _fill_tops(self, s: diary.Summary):
        for t in (self.top_songs, self.top_artists, self.top_albums, self.top_genres):
            t.clear()
        for p, n, secs in s.top_songs:
            it = QTreeWidgetItem([p.title, p.artist, str(n), diary.clock(secs)])
            it.setData(0, Qt.UserRole, (p.path, p.sub))
            self.top_songs.addTopLevelItem(it)
        for name, n, secs in s.top_artists:
            it = QTreeWidgetItem([name, str(n), diary.clock(secs)])
            it.setData(0, Qt.UserRole, name)
            self.top_artists.addTopLevelItem(it)
        for title, artist, aid, n, secs in s.top_albums:
            it = QTreeWidgetItem([title or "Without a name", artist, str(n), diary.clock(secs)])
            it.setData(0, Qt.UserRole, aid)
            self.top_albums.addTopLevelItem(it)
        for name, n, secs in s.top_genres:
            self.top_genres.addTopLevelItem(QTreeWidgetItem([name, str(n), diary.clock(secs)]))

    def _fill_history(self, s: diary.Summary):
        self.history.clear()
        fmt = "%H:%M" if self.kind == "day" else "%a %d %b, %H:%M" if self.kind in ("week", "month") else "%d %b, %H:%M"
        items = []
        for p in s.plays[:HISTORY]:
            it = QTreeWidgetItem([dt.datetime.fromtimestamp(p.at).strftime(fmt), p.title, p.artist, p.album, diary.clock(p.seconds)])
            it.setData(0, Qt.UserRole, (p.path, p.sub))
            if p.song is None:
                for c in range(5):
                    it.setForeground(c, QColor(theme.TEXT_DIM))
                it.setToolTip(1, "No longer in the library")
            items.append(it)
        self.history.addTopLevelItems(items)
        more = len(s.plays) - HISTORY
        self.history_title.setText("Played" + (f" (the latest {HISTORY:,} of {len(s.plays):,})" if more > 0 else ""))

    # ---- doing
    def _play(self, it: QTreeWidgetItem):
        key = it.data(0, Qt.UserRole)
        if not key:
            return
        row = self.page.lib.by_path(key[0], key[1])
        if row is None:
            self.page.tell("That song is no longer in the library.")
            return
        self.page.play([row], 0, "the listening diary")

    def _go(self, kind: str, value):
        if value:
            self.page.go(kind, value)
            w = self.page.window()
            w.raise_()
            w.activateWindow()

    def _forget(self):
        s = self.summary
        if not s:
            return
        what = {"day": "this day", "week": "this week", "month": "this month", "year": "this year"}[self.kind]
        if QMessageBox.question(self, "Forget", f"Take {s.label.lower() if s.label in ('Today', 'Yesterday', 'This week') else s.label} "
                                f"out of the diary: {len(s.plays):,} plays? The songs' play counts stay as they are. "
                                f"This can't be undone.") != QMessageBox.Yes:
            return
        self.page.lib.forget_plays(diary.stamp(s.start), diary.stamp(s.end))
        self.page.tell(f"Forgotten: {what}.")
        self.refresh()
