"""The Stage's list of songs: levels from left to right, the chosen song large on a line that stays where it is, and the others gliding
past it. It opens when a folder, a genre or a playlist is chosen."""
from __future__ import annotations

import math
import os
import threading
import time
from collections import OrderedDict, deque

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from .. import access, theme
from . import tags
from .covers import drawn
from .side import kids_of, tree_of
from .tags import fold
from .ui import clock, context_menu, count, elide, font
from .views import PILL_W, draw_pill

MICRO = 3           # a folder with fewer songs than this (with its own folders) has them shown in the folder around it
AHEAD = 90          # songs that are fetched around the one that's looked at
SMOOTH = .17        # seconds it takes to get there, about
FULL, SMALL = 25, 14.5   # titles are written in the first size; smaller ones are drawn smaller, so they grow without trembling


class Art(QObject):
    """Pictures in the songs themselves, for those whose album is only a folder. Read in the background."""
    ready = Signal()
    _got = Signal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._have: OrderedDict[str, QPixmap | None] = OrderedDict()
        self._want: deque[str] = deque()
        self._asked: set[str] = set()
        self._cond = threading.Condition()
        self._stop = False
        self._thread: threading.Thread | None = None
        self._got.connect(self._on_got)

    def get(self, path: str) -> QPixmap | None:
        if path in self._have:
            self._have.move_to_end(path)
            return self._have[path]
        if path not in self._asked:
            self._asked.add(path)
            with self._cond:
                self._want.appendleft(path)
                while len(self._want) > 120:
                    self._asked.discard(self._want.pop())
                self._cond.notify()
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, daemon=True)
                self._thread.start()
        return None

    def shutdown(self):
        with self._cond:
            self._stop = True
            self._cond.notify_all()

    def _work(self):
        while True:
            with self._cond:
                while not self._want and not self._stop:
                    self._cond.wait()
                if self._stop:
                    return
                path = self._want.popleft()
            img = None
            try:
                if not os.stat(path).st_file_attributes & 0x441000:   # one that's only online isn't fetched for a picture
                    data = tags.picture(path)
                    if data:
                        img = QImage.fromData(data)
                        if not img.isNull() and max(img.width(), img.height()) > 420:
                            img = img.scaled(420, 420, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            except Exception:  # whatever a damaged file can do
                img = None
            try:
                self._got.emit(path, img)
            except RuntimeError:
                return

    def _on_got(self, path, img):
        self._asked.discard(path)
        self._have[path] = QPixmap.fromImage(img) if img is not None and not img.isNull() else None
        while len(self._have) > 300:
            self._have.popitem(last=False)
        self.ready.emit()


class SongFlow(QWidget):
    """Wheel, arrows, a finger or the mouse: it glides. Enter plays or goes in, Left goes back."""
    left = Signal()                     # back to the map
    entered = Signal(str)               # a folder in this one
    wentUp = Signal(str, object)        # to one of the levels at the left

    def __init__(self, page):
        super().__init__()
        self.page, self.player = page, page.player
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setAccessibleName("Songs")
        self.art = Art(self)
        self.art.ready.connect(self._look)
        page.covers.ready.connect(lambda _n: self._look())
        self.items: list[tuple] = []        # ("d", path, name, songs) or ("s", id)
        self.ids: list[int] = []            # the songs shown: each once, and the copies opened under it
        self.heads: list[int] = []          # each song once (a song here twice 1:1 is one, the better copy)
        self.alts: dict[int, list[int]] = {}   # a song's other copies
        self.opened: set[int] = set()       # the songs whose copies are shown after them
        self.under: dict[int, int] = {}     # a copy shown → the song it's under
        self._pill: tuple[QRectF, int] | None = None   # where the +1 of the song in the middle is, and whose
        self.first = 0                      # how many of them are folders
        self.rows: dict[int, object] = {}
        self.crumbs: list[tuple[str, object, str]] = []   # kind, value, name
        self.key: tuple = ()
        self.title = ""
        self.spot = self.to = 0.0
        self.speed = 0.0
        self.kept: dict[tuple, float] = {}  # where it was in each folder
        self._own: set[int] = set()         # albums that are only folders
        self._thumbs: dict[str, QPixmap] = {}
        self._texts: OrderedDict[tuple, QPixmap] = OrderedDict()
        self._press: tuple | None = None
        self._drag: list[tuple[float, float]] = []
        self._hover = -1
        self._hot_crumb = -1
        self._in, self._way = 1.0, 0        # how far it has come in; from where
        self._ghost: QPixmap | None = None
        self._shown_at = 0.0
        self._leaving = 0.0                 # when it began to go
        self._big: list[tuple[object, float]] = []   # the large picture at the right, and those going
        self._big_key = None
        self._told = ""
        self._typed, self._typed_at = "", 0.0
        self._at = time.perf_counter()
        self._wheel_at = 0.0
        self._touched_at = -99.0
        self._timer = QTimer(self, interval=15, timeout=self._step)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._snap = QTimer(self, singleShot=True, interval=150, timeout=self._settle)
        self._bars = QTimer(self, interval=90, timeout=self._on_bars)
        self.player.songChanged.connect(self._on_song)
        self.player.stateChanged.connect(self._look)
        self.player.ratingChanged.connect(self._forget)
        self.hide()

    def shutdown(self):
        self._timer.stop()
        self._bars.stop()
        self.art.shutdown()

    # ------------------------------------------------------------------ what's in it
    def load(self, browse, root: str, way: int = 1):
        """way: 1, further in; -1, back; 0, the same again with other songs"""
        lib = self.page.lib
        kind, value = browse.kind, browse.value
        text = bool(browse.text.strip() or browse.chips)
        key = (kind, str(value))
        if way and self.isVisible() and self.width() > 10 and not access.calm():
            self._ghost = QPixmap(self.size() * self.devicePixelRatioF())
            self._ghost.setDevicePixelRatio(self.devicePixelRatioF())
            self._ghost.fill(Qt.transparent)
            p = QPainter(self._ghost)
            self._list(p)
            p.end()
        if self.key:
            self.kept[self.key] = self.to
        was = self._focused_id()
        folders: list[tuple] = []
        if kind == "folder" and not text:
            heads = lib._heads()
            node = tree_of(lib.folders())
            want = os.path.normcase(str(value)).rstrip("\\") + "\\"
            while node is not None and os.path.normcase(node.path).rstrip("\\") + "\\" != want:
                node = next((k for k in node.kids.values() if want.startswith(os.path.normcase(k.path).rstrip("\\") + "\\")), None)
            small: list[str] = []
            if node is not None:
                for label, k in kids_of(node, False):
                    if k.total >= MICRO:
                        folders.append(("d", k.path, label, k.total))
                    else:       # a folder of a song or two isn't a stop of its own: its songs join this list
                        todo = [k]
                        while todo:
                            n = todo.pop()
                            if n.n:
                                small += lib.folder_group(n.path, heads)
                            todo += n.kids.values()
            # with the alike folders it stands for, and those whose songs joined it; with all that's in it if it shows no folders
            w, a = lib.folder_where(str(value), node is None or not node.kids, heads)
            top = os.path.normcase(lib.head_of(str(value), heads)).rstrip("\\")
            place = any(flat for _p, flat in heads.tops.get(top, ())) if heads else False   # songs from many folders: by artist
            self.ids = lib.ids(w, a, "s.artist_key, s.title_key" if place else "s.own_album, s.disc, s.track, s.title_key")
            for i in range(0, len(small), 900):
                part = small[i:i + 900]
                self.ids += lib.ids(f"s.folder COLLATE NOCASE IN ({','.join('?' * len(part))})", part, "s.artist_key, s.title_key")
        elif kind == "playlist" and not text:
            rule = next((r for i, _, r in lib.playlists() if i == value), "")
            where, args, _ = browse.where()
            self.ids = lib.ids(where, args, browse.song_order()) if rule else lib.playlist_ids(value)
        else:
            where, args, _ = browse.where()
            order = "s.folder COLLATE NOCASE, s.disc, s.track, s.title_key" if kind == "folder" else "a.title_key, s.album_id, s.disc, s.track, s.title_key"
            self.ids = lib.ids(where, args, order)
        # a song here twice 1:1 is one item, its copies after it once its +1 is clicked; not among the duplicates, nor in a playlist
        # made by hand, where each copy was put on purpose
        hand = kind == "playlist" and not next((r for i, _, r in lib.playlists() if i == value), "")
        self.heads, self.alts = (list(self.ids), {}) if kind == "duplicates" or hand else lib.one_each(self.ids)
        self.opened = set()
        self._lay_ids()
        self.items = folders + [("s", i) for i in self.ids]
        self.first = len(folders)
        self.rows.clear()
        self._covers_in = {}
        self._own = {r[0] for r in lib.db.execute("SELECT id FROM albums WHERE key LIKE 'none|%'")}
        self.title = browse.title()
        self.key = key
        self._path(kind, value, root)
        now = self.player.now()
        at = None
        if way == 0 and was is not None and self.place_of(was) >= 0:
            at = self.place_of(was)
        elif now is not None and self.place_of(now.id) >= 0 and way >= 0 and key not in self.kept:
            at = self.place_of(now.id)
        at = self.kept.get(key, 0.0) if at is None else at
        self.spot = self.to = float(max(0, min(len(self.items) - 1, round(at))))
        self.speed = 0.0
        if way and not access.calm():
            self._in, self._way = 0.0, way
        elif way:
            self._in = 1.0
        self._big_key = None
        self._run()

    def _path(self, kind, value, root):
        """The levels at the left."""
        self.crumbs = []
        if kind == "folder":
            path, top = str(value).rstrip("\\"), str(root or value).rstrip("\\")
            if not os.path.normcase(path + "\\").startswith(os.path.normcase(top + "\\")):
                top = path
            steps = [top]
            rest = path[len(top):].strip("\\")
            for part in rest.split("\\") if rest else []:
                steps.append(steps[-1] + "\\" + part)
            have = {os.path.normcase(f).rstrip("\\") for f, _ in self.page.lib.folders()}
            for i, s in enumerate(steps):  # levels with nothing but one folder in them aren't levels
                if i in (0, len(steps) - 1) or os.path.normcase(s) in have or len({h[len(s) + 1:].split("\\")[0] for h in have if h.startswith(os.path.normcase(s) + "\\")}) > 1:
                    self.crumbs.append(("folder", s + ("\\" if s.endswith(":") else ""), os.path.basename(s) or s))
        else:
            self.crumbs.append((kind, value, self.title))

    def up(self):
        """One level back."""
        if len(self.crumbs) > 1:
            k, v, _ = self.crumbs[-2]
            self.wentUp.emit(k, v)
        else:
            self.left.emit()

    def _lay_ids(self):
        ids, under = [], {}
        for h in self.heads:
            ids.append(h)
            if h in self.opened:
                for a in self.alts.get(h, ()):
                    ids.append(a)
                    under[a] = h
        self.ids, self.under = ids, under

    def place_of(self, song: int) -> int:
        """Where a song is among the items; a copy that isn't shown is where its song is. -1: not here."""
        try:
            return self.first + self.ids.index(song)
        except ValueError:
            head = next((h for h, v in self.alts.items() if song in v), 0)
            return self.first + self.ids.index(head) if head and head in self.ids else -1

    def toggle(self, head: int) -> bool:
        """Shows a song's other copies after it, or hides them; it stays where it is. Says whether they're shown."""
        if not self.alts.get(head) or head not in self.ids:
            return False
        was = self._focused_id()
        (self.opened.discard if head in self.opened else self.opened.add)(head)
        self._lay_ids()
        self.items = self.items[:self.first] + [("s", i) for i in self.ids]
        at = self.place_of(was if was is not None and was in self.ids else head)
        self.spot = self.to = float(max(0, at))
        self._run()
        n = len(self.alts[head])
        access.announce(self, ("1 more copy" if n == 1 else f"{n} more copies") + (" shown" if head in self.opened else " hidden"))
        return head in self.opened

    def _focused_id(self):
        i = round(self.to)
        return self.items[i][1] if 0 <= i < len(self.items) and self.items[i][0] == "s" else None

    def row(self, i: int):
        """The song at this place, or None for a folder."""
        if not 0 <= i < len(self.items) or self.items[i][0] != "s":
            return None
        sid = self.items[i][1]
        r = self.rows.get(sid)
        if r is None:
            lo = max(self.first, i - AHEAD)
            part = [x[1] for x in self.items[lo:lo + 2 * AHEAD] if x[1] not in self.rows]
            if len(self.rows) > 3000:
                self.rows.clear()
            self.rows.update(self.page.lib.rows(part))
            r = self.rows.get(sid)
        return r

    def _forget(self):
        self.rows.clear()
        self._look()

    def index(self) -> int:
        return max(0, min(len(self.items) - 1, round(self.to)))

    # ------------------------------------------------------------------ doing
    def play(self, i: int):
        if not 0 <= i < len(self.items):
            return
        if self.items[i][0] == "d":
            self.entered.emit(self.items[i][1])
            return
        now = self.player.now()
        r = self.row(i)
        if r is None:
            return
        if now is not None and now.id == r.id and self.player.playing:
            self.player.toggle()
            return
        at = i - self.first
        lo = max(0, min(at - 10000, len(self.ids) - 20000))
        ids = self.ids[lo:lo + 20000]
        got = self.page.lib.rows(ids)
        rows = [got[x] for x in ids if x in got]
        k = next((n for n, x in enumerate(rows) if x.id == r.id), 0)
        self.page.play(rows, k, self.title, True)

    def menu(self, i: int, at):
        if not 0 <= i < len(self.items):
            return
        if self.items[i][0] == "d":
            self.page.folder_menu(self.items[i][1], at)
        else:
            r = self.row(i)
            if r is not None:
                head = r.id if self.alts.get(r.id) else self.under.get(r.id, 0)
                extra = None
                if head:
                    n, shown = len(self.alts[head]), head in self.opened
                    words = ("Hide " if shown else "Show ") + ("the other copy" if n == 1 else f"the {n} other copies")
                    extra = lambda m: m.addAction(words, lambda: self.toggle(head))
                context_menu(self.page, [r], self, at, extra)

    def go(self, i: float, quick: bool = False):
        """Glides there."""
        n = len(self.items)
        if not n:
            return
        self._touched_at = time.monotonic()
        self.to = max(0.0, min(n - 1.0, float(i)))
        if quick or access.calm():
            self.spot, self.speed = self.to, 0.0
        elif abs(self.to - self.spot) > 40:  # a long way: what's far is left out
            self.spot = self.to - math.copysign(40, self.to - self.spot)
        self._run()
        if abs(self.to - round(self.to)) < 1e-6:
            self._say()

    def _say(self):
        i = self.index()
        if not self.items:
            return
        it = self.items[i]
        r = self.row(i)
        t = f"{it[2]}, folder, {count(it[3], 'song')}" if it[0] == "d" else f"{r.title}, {r.artist}" if r is not None else ""
        if r is not None and self.alts.get(r.id):
            n = len(self.alts[r.id])
            t += f", also here as {'1 more copy' if n == 1 else f'{n} more copies'}: the menu shows {'it' if n == 1 else 'them'}"
        elif r is not None and r.id in self.under:
            t += ", a copy"
        if t and t != self._told:
            self._told = t
            access.announce(self, t)

    def _settle(self):
        self.go(round(self.to))

    def _on_song(self):
        """Another song plays: if nobody is looking around, it glides there."""
        now = self.player.now()
        if now is not None and self.isVisible() and self.place_of(now.id) >= 0 and time.monotonic() - self._touched_at > 5:
            self.go(self.place_of(now.id))
            self._touched_at = -99.0
        self._look()

    # ------------------------------------------------------------------ what moves
    def _run(self):
        self._at = time.perf_counter()
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def _look(self):
        if self.isVisible():
            self.update()

    def come(self):
        """It's there, if it wasn't."""
        if self._leaving or not self.isVisible():
            self._leaving = 0.0
            self._ghost = None
            self.hide()
            self.show()
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)

    def away(self):
        """It goes, softly."""
        if not self.isVisible() or self._leaving:
            return
        if self.key:
            self.kept[self.key] = self.to
        if access.calm():
            self.hide()
            return
        self._leaving = time.perf_counter()
        self._press = None
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._run()

    @property
    def open(self) -> bool:
        return self.isVisible() and not self._leaving

    def showEvent(self, e):
        super().showEvent(e)
        self._shown_at = time.perf_counter()
        self._bars.start()
        self._run()

    def hideEvent(self, e):
        self._timer.stop()
        self._bars.stop()
        self._press = None
        super().hideEvent(e)

    def _on_bars(self):
        if self.player.playing and not self.player.paused and not self._timer.isActive():
            now = self.player.now()
            i = self.place_of(now.id) if now is not None else -1
            if i >= 0:
                c, _ = self._place(i - self.spot)
                if -60 < c.y() < self.height() + 60:
                    self.update(QRectF(c.x() - 70, c.y() - 70, 140, 140).toAlignedRect())

    def _step(self):
        now = time.perf_counter()
        dt, self._at = min(.05, now - self._at), now
        if self._press is None or not self._press[3]:
            x = 2 / SMOOTH * dt
            e = 1 / (1 + x + .48 * x * x + .235 * x * x * x)
            c = self.spot - self.to
            t = (self.speed + 2 / SMOOTH * c) * dt
            self.speed = (self.speed - 2 / SMOOTH * t) * e
            self.spot = self.to + (c + t) * e
            if abs(self.spot - self.to) < .0008 and abs(self.speed) < .01:
                self.spot, self.speed = self.to, 0.0
        if self._in < 1:
            self._in = min(1.0, self._in + dt / .42)
            if self._in >= .7:
                self._ghost = None
        self._big = [(b, t) for n, (b, t) in enumerate(self._big) if n == len(self._big) - 1 or now - t < 60 and now - self._big[-1][1] < .4]
        if self._leaving and now - self._leaving > .28:
            self._leaving = 0.0
            self.key = ()
            self.hide()
            return
        busy = self._leaving or now - self._shown_at < .4 or self.spot != self.to or self._in < 1 or self._press is not None or len(self._big) > 1 or self._big and now - self._big[-1][1] < .5
        if not busy:
            self._timer.stop()
            self._ghost = None
        self.update()

    # ------------------------------------------------------------------ where things are
    def _sizes(self) -> tuple[float, float, float]:
        h = self.height()
        big = max(76.0, min(128.0, h * .165))
        small = big * .50
        return big, small, small + max(7.0, h * .011)

    def line(self) -> float:
        """The height of the chosen one."""
        return 66 + (self.height() - 66) * .40

    def left_edge(self) -> float:
        w = self.width()
        return w * .315 if w >= 900 else 190.0 if w >= 620 else 84.0

    def _place(self, d: float) -> tuple[QPointF, float]:
        """Where the one that's so far from the chosen one is, and how much it is the chosen one (0 to 1)."""
        big, small, row = self._sizes()
        a = abs(d)
        near = 1 - min(1.0, a)
        near = near * near * (3 - 2 * near)
        first = big / 2 + small / 2 + 24 if d > 0 else big / 2 + small / 2 + 46
        e = min(1.0, a)
        e = e * e * (3 - 2 * e) * .35 + e * .65
        y = first * e + max(0.0, a - 1) * row
        return QPointF(self.left_edge(), self.line() + math.copysign(y, d)), near

    def _reach(self) -> tuple[int, int]:
        _, _, row = self._sizes()
        return int(self.line() / row) + 2, int((self.height() - self.line()) / row) + 2

    def _hit(self, p) -> int:
        if p.x() < self.left_edge() - 80:
            return -1
        up, down = self._reach()
        big, small, row = self._sizes()
        for i in sorted(range(max(0, int(self.spot) - up), min(len(self.items), int(self.spot) + down + 1)), key=lambda i: abs(i - self.spot)):
            c, near = self._place(i - self.spot)
            s = small + (big - small) * near
            if abs(p.y() - c.y()) <= max(s, row) / 2 and p.x() < self.width() - (330 if self._wide() else 24):
                return i
        return -1

    def _wide(self) -> bool:
        return self.width() >= 1080 and self.height() >= 420

    def _crumb_rects(self) -> list[tuple[QRectF, int]]:
        """The levels at the left: the last ones that fit."""
        w = self.width()
        if w < 620:
            return []
        s = 62.0 if w >= 900 else 48.0
        x = self.left_edge() - self._sizes()[0] / 2 - 46 - s / 2
        out = []
        for i in range(len(self.crumbs) - 1, -2, -1):
            if x - s / 2 < 14:
                break
            out.append((QRectF(x - s / 2, self.line() - s / 2, s, s), i))
            x -= s + 58
        return out

    # ------------------------------------------------------------------ mouse, wheel, keys
    def wheelEvent(self, e):
        n = len(self.items)
        if not n:
            return
        now = time.perf_counter()
        fine = e.pixelDelta().y()
        if fine and e.phase() != Qt.NoScrollPhase:   # a touchpad: exactly as far as the fingers go
            self._touched_at = time.monotonic()
            self.to = max(0.0, min(n - 1.0, self.to - fine / self._sizes()[2]))
            self._snap.start()
            self._run()
        else:
            d = -e.angleDelta().y() / 120
            quick = 2.5 if now - self._wheel_at < .045 else 1.0
            if abs(d) >= 1:
                self.go(round(self.to) + round(d * quick) if abs(d * quick) >= 1 else round(self.to) + math.copysign(1, d))
            else:  # a wheel without notches
                self._touched_at = time.monotonic()
                self.to = max(0.0, min(n - 1.0, self.to + d))
                self._snap.start()
                self._run()
        self._wheel_at = now
        e.accept()

    def mousePressEvent(self, e):
        self.setFocus(Qt.MouseFocusReason)
        p = e.position()
        if time.perf_counter() - self._shown_at < .30:  # the second half of the click that opened it
            e.accept()
            return
        if e.button() == Qt.LeftButton and self._pill is not None and self._pill[0].adjusted(-4, -6, 4, 6).contains(p):
            self.toggle(self._pill[1])      # the +1 of the song in the middle: its copies shown or hidden
            e.accept()
            return
        if e.button() == Qt.LeftButton:
            k = next((i for r, i in self._crumb_rects() if r.adjusted(-12, -10, 12, 34).contains(p)), -2)
            self._press = (p, self.spot, k, False)
            self._drag = [(time.perf_counter(), p.y())]
        elif e.button() == Qt.RightButton:
            i = self._hit(p)
            if i >= 0:
                self.go(i)
                self.menu(i, e.globalPosition().toPoint())
        elif e.button() == Qt.BackButton:
            self.up()
        e.accept()

    def mouseMoveEvent(self, e):
        p = e.position()
        if self._press is not None and self._press[2] == -2:
            p0, pos0, k, moved = self._press
            if moved or abs(p.y() - p0.y()) > 7:
                self._press = (p0, pos0, k, True)
                self._touched_at = time.monotonic()
                at = pos0 - (p.y() - p0.y()) / self._sizes()[2]
                lim = len(self.items) - 1.0
                self.spot = at if 0 <= at <= lim else at * .3 if at < 0 else lim + (at - lim) * .3   # a little over the end
                self.to, self.speed = self.spot, 0.0
                self._drag = [d for d in self._drag if time.perf_counter() - d[0] < .12] + [(time.perf_counter(), p.y())]
                self.setCursor(Qt.ClosedHandCursor)
                self._run()
            return
        h = self._hit(p)
        c = next((i for r, i in self._crumb_rects() if r.adjusted(-12, -10, 12, 34).contains(p)), -2)
        if h != self._hover or c != self._hot_crumb:
            self._hover, self._hot_crumb = h, c
            self.setCursor(Qt.PointingHandCursor if h >= 0 or c > -2 else Qt.ArrowCursor)
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton or self._press is None:
            return
        p0, _, k, moved = self._press
        self._press = None
        self.setCursor(Qt.ArrowCursor)
        if moved:  # it glides on, and comes to rest on a song
            (t0, y0), (t1, y1) = self._drag[0], self._drag[-1]
            v = -(y1 - y0) / max(.016, t1 - t0) / self._sizes()[2] if time.perf_counter() - t1 < .08 else 0.0
            self.speed = max(-60.0, min(60.0, v))
            self.go(round(self.spot + self.speed * .24))
            return
        if k > -2:
            if k < 0:
                self.left.emit()
            elif k == len(self.crumbs) - 1:
                self.up()
            else:
                self.wentUp.emit(self.crumbs[k][0], self.crumbs[k][1])
            return
        i = self._hit(e.position())
        if i >= 0:
            if i == self.index() and abs(self.spot - i) < .6:
                self.play(i)
            else:
                self.go(i)

    def mouseDoubleClickEvent(self, e):
        i = self._hit(e.position())
        if e.button() == Qt.LeftButton and i >= 0 and i != self.index():
            self.go(i)
            self.play(i)
        elif i < 0:
            e.accept()

    def leaveEvent(self, e):
        self._hover, self._hot_crumb = -1, -2
        self.update()

    def keyPressEvent(self, e):
        k, i = e.key(), self.index()
        step = {Qt.Key_Down: 1, Qt.Key_Up: -1, Qt.Key_PageDown: 8, Qt.Key_PageUp: -8}.get(k)
        if step and not e.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
            if e.isAutoRepeat() and abs(step) == 1:  # held: the longer, the quicker
                self._held += 1
                step *= 1 + min(4, self._held // 14)
            else:
                self._held = 0
            self.go(i + step)
        elif k == Qt.Key_Home:
            self.go(0)
        elif k == Qt.Key_End:
            self.go(len(self.items) - 1)
        elif k in (Qt.Key_Return, Qt.Key_Enter) or k == Qt.Key_Right and not e.modifiers() and self.items and self.items[i][0] == "d":
            self.play(i)
        elif k in (Qt.Key_Left, Qt.Key_Backspace) and not e.modifiers():
            self.up()
        elif k == Qt.Key_Menu:
            c, _ = self._place(0)
            self.menu(i, self.mapToGlobal((c + QPointF(60, 20)).toPoint()))
        elif e.text() and e.text().isprintable() and not e.modifiers() & (Qt.ControlModifier | Qt.AltModifier) and not e.text().isspace() and access_letters(e):
            self._find(e.text())
        else:
            super().keyPressEvent(e)

    _held = 0

    def _find(self, t: str):
        now = time.monotonic()
        self._typed = (self._typed if now - self._typed_at < 1.0 else "") + fold(t)
        self._typed_at = now
        n = len(self.items)
        if not n:
            return
        by: dict[int, str] = {}
        for k in range(0, len(self.ids), 900):
            part = self.ids[k:k + 900]
            by.update(self.page.lib.db.execute(f"SELECT id, title FROM songs WHERE id IN ({','.join('?' * len(part))})", part).fetchall())
        i = self.index()
        for k in list(range(i + (len(self._typed) == 1), n)) + list(range(0, i + 1)):
            it = self.items[k]
            if fold(it[2] if it[0] == "d" else by.get(it[1], "")).startswith(self._typed):
                self.go(k)
                return

    # ------------------------------------------------------------------ pictures
    def cover(self, r, size: int = 360) -> QPixmap:
        pm = None
        if r.album_id is None or r.album_id in self._own or not r.album_id:
            pm = self.art.get(r.path)
        if pm is None and r.cover and not (r.album_id in self._own):
            pm = self.page.covers.get(r.cover, size) or self.page.covers.get(r.cover, 360)
        if pm is None:
            k = ("", r.title, r.artist) if r.album_id in self._own or not r.album_id else ("a", r.album or r.title, r.artist)
            pm = self._thumbs.get(str(k))
            if pm is None:
                if len(self._thumbs) > 400:
                    self._thumbs.clear()
                pm = self._thumbs[str(k)] = drawn(k[1], k[2], 360)
        return pm

    def folder(self, path: str) -> QPixmap:
        """A folder with covers of what's in it."""
        names = self._covers_in.get(path)
        if names is None:
            where, args = self.page.lib.folder_where(path)
            names = self._covers_in[path] = [(r[0], r[1]) for r in self.page.lib.db.execute(
                f"SELECT DISTINCT a.cover, a.title FROM songs s JOIN albums a ON a.id = s.album_id WHERE {where} AND a.cover NOT IN ('', '-') LIMIT 4", args)]
            if len(self._covers_in) > 500:
                self._covers_in = {path: names}
        pms = [pm for pm in (self.page.covers.get(n, 360) for n, _ in names) if pm is not None]
        return folder_picture(pms, os.path.basename(path.rstrip("\\")) or path, self._thumbs)

    @staticmethod
    def _picture(p, q: QRectF, pm: QPixmap):
        p.drawPixmap(q, pm, QRectF(pm.rect()))

    _covers_in: dict = {}

    # ------------------------------------------------------------------ drawing
    def paintEvent(self, _e):
        p = QPainter(self)
        w = self.width()
        now = time.perf_counter()
        k = 1.0 if access.calm() else min(1.0, (now - self._shown_at) / .35)
        if self._leaving:
            k = min(k, max(0.0, 1 - (now - self._leaving) / .28))
        g = QLinearGradient(0, 0, w, 0)
        for at, a in ((0, 212), (.36, 196), (.64, 128), (1, 150 if self._wide() else 96)):
            g.setColorAt(at, QColor(4, 5, 14, round(a * k)))
        p.fillRect(self.rect(), g)
        if self._ghost is not None and self._in < .7:
            x = self._in / .7
            p.setOpacity((1 - x) ** 1.5)
            p.drawPixmap(QPointF(-self._way * 130 * x * x, 0), self._ghost)
        p.setOpacity(k)
        if self._in < 1:
            x = self._in
            e = 1 - (1 - x) ** 3
            p.setOpacity(k * min(1.0, x * 1.6))
            p.translate(self._way * 150 * (1 - e), 0)
        if self._leaving:
            p.translate(90 * (1 - k), 0)
        self._list(p)
        p.resetTransform()
        p.setOpacity(k)
        self._levels(p)
        if self._wide():
            self._large(p)
        self._where(p)
        p.setOpacity(1.0)

    def _text(self, t: str, weight, colour: str, glow: bool) -> QPixmap:
        """A title, written once in its full size."""
        key = (t, int(weight), colour, glow)
        pm = self._texts.get(key)
        if pm is not None:
            self._texts.move_to_end(key)
            return pm
        f = font(FULL, weight)
        fm = QFontMetricsF(f)
        dpr = self.devicePixelRatioF()
        pad = 14
        out = QPixmap(round((fm.horizontalAdvance(t) + 2 * pad) * dpr) + 2, round((fm.height() + 2 * pad) * dpr))
        out.setDevicePixelRatio(dpr)
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setFont(f)
        at = QPointF(pad, pad + fm.ascent())
        if glow:  # soft light around it: the same writing, made small and large again
            img = QImage(out.size(), QImage.Format_ARGB32_Premultiplied)
            img.setDevicePixelRatio(dpr)
            img.fill(0)
            q = QPainter(img)
            q.setFont(f)
            q.setPen(QPen(QColor(255, 214, 186), 2))
            for dx, dy in ((0, 0), (1.2, 0), (-1.2, 0), (0, 1.2), (0, -1.2)):
                q.drawText(at + QPointF(dx, dy), t)
            q.end()
            img.setDevicePixelRatio(1)
            for k, a in ((9, .75), (5, .45)):
                soft = img.scaled(max(1, img.width() // k), max(1, img.height() // k), Qt.IgnoreAspectRatio, Qt.SmoothTransformation).scaled(img.size(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                p.setOpacity(a)
                p.drawImage(QRectF(0, 0, out.width() / dpr, out.height() / dpr), soft)
            p.setOpacity(1.0)
        p.setPen(QColor(colour))
        p.drawText(at, t)
        p.end()
        self._texts[key] = out
        while len(self._texts) > 160:
            self._texts.popitem(last=False)
        return out

    def _write(self, p, t: str, x: float, y: float, size: float, weight=QFont.Medium, colour: str = "#ffffff", glow: bool = False):
        """In the middle of y, in any size, without trembling while it grows."""
        pm = self._text(t, weight, colour, glow)
        k = size / FULL
        w, h = pm.deviceIndependentSize().width() * k, pm.deviceIndependentSize().height() * k
        p.drawPixmap(QRectF(x - 14 * k, y - h / 2, w, h), pm, QRectF(pm.rect()))

    def _list(self, p):
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self._pill = None
        n = len(self.items)
        o = p.opacity()
        if not n:
            p.setFont(font(16))
            p.setPen(QColor("#d4d7e6"))
            p.drawText(QRectF(self.left_edge() - 40, self.line() - 20, 400, 40), int(Qt.AlignLeft | Qt.AlignVCenter), "Nothing found." if self.page.browse.text.strip() or self.page.browse.chips else "Nothing here.")
            return
        big, small, row = self._sizes()
        up, down = self._reach()
        now = self.player.now()
        edge = self.width() - (370 if self._wide() else 34)
        order = sorted(range(max(0, math.floor(self.spot) - up), min(n, math.floor(self.spot) + down + 2)), key=lambda i: -abs(i - self.spot))
        for i in order:
            d = i - self.spot
            c, near = self._place(d)
            s = small + (big - small) * near
            if c.y() < -s or c.y() > self.height() + s:
                continue
            away = abs(d)
            fade = max(0.0, (.74 - .075 * away) if d > 0 else (.60 - .11 * away)) * (1 - near) + near
            fade *= max(0.0, min(1.0, (c.y() - 60) / 46)) if d < 0 else max(0.0, min(1.0, (self.height() - 4 - c.y()) / 70))
            if i == self._hover and near < .5:
                fade = min(1.0, fade + .22)
            if fade <= .01:
                continue
            p.setOpacity(o * fade)
            it = self.items[i]
            r = self.row(i)
            q = QRectF(c.x() - s / 2, c.y() - s / 2, s, s)
            on = r is not None and now is not None and now.id == r.id
            if it[0] == "d":
                self._picture(p, q, self.folder(it[1]))
                name, sub, low = it[2], "Folder", count(it[3], "song")
            elif r is not None:
                rad = 3 + 4 * near
                if near > .02:
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(0, 0, 0, round(120 * near)))
                    p.drawRoundedRect(q.translated(0, 5 * near), rad, rad)
                pm = self.cover(r)
                path = QPainterPath()
                path.addRoundedRect(q, rad, rad)
                k = min(pm.width(), pm.height())
                src = QRectF(0, 0, k, k)
                src.moveCenter(QRectF(pm.rect()).center())
                p.save()
                p.setClipPath(path, Qt.IntersectClip)
                p.drawPixmap(q, pm, src)
                p.restore()
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor(theme.ACCENT) if on else QColor(255, 255, 255, 60 + round(60 * near)), 1.2 + .8 * near))
                p.drawPath(path)
                if on:
                    self._playing(p, q)
                name, sub, low = r.title, ", ".join(x for x in (r.artist, r.album if r.album_id and r.album_id not in self._own else "") if x), clock(r.duration)
                if r.id in self.under:      # a copy: where it is tells it from the song it's under
                    sub = "A copy, in " + os.sep.join(os.path.dirname(r.path).split(os.sep)[-2:])
            else:
                continue
            x = c.x() + s / 2 + 20 + 4 * near
            size = SMALL + (FULL - SMALL) * near
            full = font(FULL, QFont.Medium)
            t = elide(name, full, max(60.0, edge - c.x() - small / 2 - 20) * FULL / SMALL)      # as it's written when it's small
            p.setOpacity(o * fade)
            if near > .02:
                tall = elide(name, full, max(60.0, edge - c.x() - big / 2 - 24))                # ... and when it's large
                p.setOpacity(o * fade * (1 if t == tall else 1 - near))
                self._write(p, t, x, c.y(), size, QFont.Medium, "#ffffff", False)
                p.setOpacity(o * fade * near)
                self._write(p, tall, x, c.y(), size, QFont.Medium, "#ffffff", True)
                p.setOpacity(o * near * near)
                f = font(13.5)
                p.setFont(f)
                p.setPen(QColor("#d4d7e6"))
                p.drawText(QRectF(x, c.y() - 42, edge - x, 22), int(Qt.AlignLeft | Qt.AlignVCenter), elide(sub, f, edge - x))
                p.drawText(QRectF(x, c.y() + 20, edge - x, 22), int(Qt.AlignLeft | Qt.AlignVCenter), low)
                if r is not None:
                    w = QFontMetricsF(f).horizontalAdvance(low)
                    end = self._badge(p, x + w + 14, c.y() + 31, r)
                    n = len(self.alts.get(r.id, ()))
                    if n:           # here more than once: +1 shows the others after it
                        pr = QRectF(end + 10, c.y() + 22, PILL_W, 18)
                        draw_pill(p, pr, n, r.id in self.opened)
                        if near > .5:
                            self._pill = (pr, r.id)
            else:
                self._write(p, t, x, c.y(), size, QFont.Medium, theme.ACCENT if on else "#9da1b4" if r is not None and r.id in self.under else "#e4e6f0")
        p.setOpacity(o)

    def _badge(self, p, x, y, r):
        t = r.format
        f = font(11, QFont.DemiBold, mono=True)
        w = QFontMetricsF(f).horizontalAdvance(t) + 14
        q = QRectF(x, y - 9, w, 18)
        p.setBrush(QColor(255, 255, 255, 22))
        p.setPen(QPen(QColor(255, 213, 120) if r.lossless else QColor(255, 255, 255, 110), 1))
        p.drawRoundedRect(q, 4, 4)
        p.setFont(f)
        p.setPen(QColor(255, 226, 160) if r.lossless else QColor("#e4e6f0"))
        p.drawText(q, Qt.AlignCenter, t)
        x = q.right() + 12
        p.setFont(theme.icon_font(13))
        if r.fav:
            p.setPen(QColor(theme.ACCENT))
            p.drawText(QRectF(x, y - 10, 18, 20), Qt.AlignCenter, theme.ICONS["star_on"])
            x += 22
        for k in range(r.rating or 0):
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.ACCENT))
            p.drawEllipse(QPointF(x + 4 + k * 12, y), 3.4, 3.4)
        return x + (r.rating or 0) * 12        # where what follows may go

    def _playing(self, p, q: QRectF):
        """Three bars over the picture of the one that sounds."""
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(6, 7, 16, 150))
        s = min(34.0, q.width() * .46)
        b = QRectF(q.center().x() - s / 2, q.center().y() - s / 2, s, s)
        p.drawRoundedRect(b, s * .2, s * .2)
        p.setBrush(QColor("#ffffff"))
        t = time.perf_counter()
        still = self.player.paused or not self.player.playing
        for k in range(3):
            v = .22 if still else .30 + .45 * abs(math.sin(t * (4.1 + k * 1.3) + k * 1.9))
            w = s * .14
            p.drawRoundedRect(QRectF(b.center().x() + (k - 1) * s * .22 - w / 2, b.center().y() + s * .26 - s * .62 * v, w, s * .62 * v), w * .4, w * .4)

    def _levels(self, p):
        """Where this is: back to the map, the folders around it."""
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        o = p.opacity()
        rects = self._crumb_rects()
        y = self.line()
        big = self._sizes()[0]
        if not rects:
            p.setFont(theme.icon_font(16))
            p.setPen(QColor("#d4d7e6"))
            p.drawText(QRectF(8, y - 20, 34, 40), Qt.AlignCenter, theme.ICONS["back"])
            return
        x_next = self.left_edge() - big / 2
        for n, (q, i) in enumerate(rects):
            hot = i == self._hot_crumb
            p.setOpacity(o * (1.0 if n == 0 or hot else .62))
            # an arrow between this and the next
            ax = (q.right() + x_next) / 2
            path = QPainterPath()
            path.moveTo(ax - 6, y)
            path.lineTo(ax + 5, y - 8)
            path.lineTo(ax + 5, y + 8)
            path.closeSubpath()
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#ffffff"))
            p.drawPath(path)
            r = q.adjusted(-3, -3, 3, 3) if hot else q
            if i < 0:  # the map
                p.setBrush(QColor(20, 22, 42, 225))
                p.setPen(QPen(QColor(255, 255, 255, 70), 1.2))
                p.drawRoundedRect(r, 9, 9)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor("#ffffff") if hot else QColor("#c8ccdc"))
                u = r.width() / 5.2
                for a in range(2):
                    for b in range(2):
                        p.drawRoundedRect(QRectF(r.center().x() + (a - 1) * u * 1.25 + u * .12, r.center().y() + (b - 1) * u * 1.25 + u * .12, u, u), 2.5, 2.5)
                name = "All"
            else:
                kind, value, name = self.crumbs[i]
                if kind == "folder":
                    self._picture(p, r, self.folder(str(value)))
                else:
                    few = []
                    for k in range(self.first, min(len(self.items), self.first + 40)):
                        row = self.row(k)
                        if row is not None and (row.cover or row.title) not in [x[0] for x in few]:
                            few.append((row.cover or row.title, self.cover(row)))
                        if len(few) == 4:
                            break
                    self._picture(p, r, folder_picture([x[1] for x in few], name, self._thumbs, False))
            f = font(12.5, QFont.DemiBold if n == 0 else QFont.Medium)
            p.setFont(f)
            p.setPen(QColor("#ffffff"))
            p.drawText(QRectF(q.center().x() - 62, q.bottom() + 6, 124, 20), int(Qt.AlignHCenter | Qt.AlignTop), elide(name, f, 124))
            x_next = q.left()
        p.setOpacity(o)

    def _large(self, p):
        """At the right: the chosen song's cover, large, one fading into the next."""
        i = self.index()
        r = self.row(i)
        pm = None
        key = None
        if r is not None:
            pm, key = self.cover(r, 1200), (r.path if r.album_id in self._own or not r.album_id else r.cover or r.album)
            key = (key, pm.cacheKey())
        elif self.items:
            pm = self.folder(self.items[i][1])
            key = (self.items[i][1], pm.cacheKey())
        solid = r is not None        # a folder isn't square
        now = time.perf_counter()
        if key != self._big_key:
            same = self._big_key is not None and key is not None and key[0] == self._big_key[0]
            self._big_key = key
            if pm is not None:
                self._big = [((pm, solid), -9.0)] if same or access.calm() else self._big[-1:] + [((pm, solid), now)]
                if not self._timer.isActive():
                    self._run()
        if not self._big:
            return
        o = p.opacity()
        s = min(self.width() * .215, self.height() * .46, 330.0)
        q = QRectF(self.width() - s - 46, self.line() - s * .42, s, s)
        x = max(0.0, min(1.0, (now - self._big[-1][1]) / .38))
        x = x * x * (3 - 2 * x)
        for n, ((b, whole), t) in enumerate(self._big):
            a = x if n == len(self._big) - 1 else 1.0 if whole and self._big[-1][0][1] and x < .98 else 1 - x
            if a <= 0:
                continue
            p.setOpacity(o * a)
            if not whole:
                self._picture(p, q, b)
                continue
            path = QPainterPath()
            path.addRoundedRect(q, 9, 9)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 120))
            p.drawRoundedRect(q.translated(0, 8), 9, 9)
            k = min(b.width(), b.height())
            src = QRectF(0, 0, k, k)
            src.moveCenter(QRectF(b.rect()).center())
            p.save()
            p.setClipPath(path)
            p.drawPixmap(q, b, src)
            p.restore()
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(255, 255, 255, 50), 1.2))
            p.drawRoundedRect(q, 9, 9)
        p.setOpacity(o)
        lines = []
        if r is not None:
            lines = [r.album if r.album_id and r.album_id not in self._own else os.path.basename(os.path.dirname(r.path)), ", ".join(x for x in (str(r.year) if r.year else "", r.genre) if x), f"Played {count(r.plays, 'time')}" if r.plays else ""]
        y = q.bottom() + 14
        for k, t in enumerate(x for x in lines if x):
            f = font(14.5 if k == 0 else 12.5, QFont.DemiBold if k == 0 else QFont.Normal)
            p.setFont(f)
            p.setPen(QColor("#ffffff" if k == 0 else "#b9bdd0"))
            p.drawText(QRectF(q.x(), y, s, 22), int(Qt.AlignLeft | Qt.AlignVCenter), elide(t, f, s))
            y += 22

    def _where(self, p):
        """Which of how many, and what can be done."""
        n = len(self.items)
        if not n:
            return
        f = font(12.5, mono=True)
        p.setFont(f)
        p.setPen(QColor(255, 255, 255, 150))
        p.drawText(QRectF(self.width() - 260, self.height() - 34, 236, 22), int(Qt.AlignRight | Qt.AlignVCenter), f"{self.index() + 1:,} / {n:,}")
        if self.width() >= 760:
            f = font(12.5)
            p.setFont(f)
            it = self.items[self.index()]
            t = "↑ ↓  browse      Enter  " + ("open" if it[0] == "d" else "play") + "      ←  back      Menu  options"
            p.drawText(QRectF(24, self.height() - 34, self.width() - 300, 22), int(Qt.AlignLeft | Qt.AlignVCenter), t)
        if n > 12:  # how far down the list this is
            h = self.height() - 66 - 60
            x = self.width() - 12
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 34))
            p.drawRoundedRect(QRectF(x, 78, 3, h), 1.5, 1.5)
            b = max(26.0, h * min(1.0, 9 / n))
            p.setBrush(QColor(255, 154, 104))
            p.drawRoundedRect(QRectF(x - .5, 78 + (h - b) * (self.spot / max(1, n - 1)), 4, b), 2, 2)


def access_letters(e) -> bool:
    """Letters look for a title only with Shift: alone they're the window's own keys (T, Q, E …)."""
    return bool(e.modifiers() & Qt.ShiftModifier) or e.text().isdigit()


def folder_picture(pms: list, name: str, kept: dict, tab: bool = True) -> QPixmap:
    """Up to four covers in a folder; without any, one drawn out of its name."""
    key = f"folder|{name}|{tab}|" + ",".join(str(x.cacheKey()) for x in pms[:4])
    out = kept.get(key)
    if out is not None:
        return out
    few = pms[:4] or [drawn(name, "", 320)]
    n = 160
    out = QPixmap(2 * n, 2 * n)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    p.scale(2, 2)
    hue = (sum(map(ord, name)) * 37 % 360) / 360
    top = 22 if tab else 0
    if tab:
        p.setPen(Qt.NoPen)
        p.setBrush(QColor.fromHsvF(hue, .42, .62))
        p.drawRoundedRect(QRectF(0, 4, 74, 40), 10, 10)
        p.drawRoundedRect(QRectF(0, 18, n, n - 18), 12, 12)
    box = QRectF(6, top + 10, n - 12, n - top - 16) if tab else QRectF(0, 0, n, n)
    path = QPainterPath()
    path.addRoundedRect(box, 9, 9)
    p.setClipPath(path)
    p.fillRect(box, QColor("#0d0e18"))
    m = len(few)
    for j, pm in enumerate(few):
        if m == 1:
            q = box
        else:
            cw, ch = (box.width() - 3) / 2, box.height() if m == 2 else (box.height() - 3) / 2
            q = QRectF(box.x() + (j % 2) * (cw + 3), box.y() + (j // 2) * (ch + 3), box.width() if m == 3 and j == 2 else cw, ch)
        k = min(pm.width() / q.width(), pm.height() / q.height())
        src = QRectF(0, 0, q.width() * k, q.height() * k)
        src.moveCenter(QRectF(pm.rect()).center())
        p.drawPixmap(q, pm, src)
    p.setClipping(False)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 46), 2))
    p.drawRoundedRect(box.adjusted(1, 1, -1, -1), 9, 9)
    p.end()
    if len(kept) > 600:
        kept.clear()
    kept[key] = out
    return out


__all__ = ["SongFlow", "Art", "folder_picture", "QApplication"]
