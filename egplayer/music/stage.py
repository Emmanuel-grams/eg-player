"""The stage: the world of the screen saver, moved by the music. Seen from above it's the map of the albums."""
from __future__ import annotations

import math
import random
import time
from typing import NamedTuple

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QSurfaceFormat
from PySide6.QtOpenGL import QOpenGLFramebufferObject
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QWidget

from .. import access, saver, theme
from . import shots
from .covers import drawn
from .tags import fold
from .ui import count, elide, font

ABOVE = 0.26     # the camera of the map, between high above (0) and the loop (1)


class Pulse:
    """What the scene needs to know of the music, smoothed."""

    def __init__(self, player):
        self.player = player
        self.bands = [0.0] * 16
        self.bass = 0.0
        self.mean = 0.0
        self.beat_at = -9.0
        self.beat = 0.0
        self._at = time.perf_counter()

    def step(self) -> tuple:
        e = self.player.engine
        on = e is not None and self.player.playing and not self.player.paused
        got = e.spectrum(16, 40.0, 12000.0) if on else None
        now = time.perf_counter()
        n = min(6.0, max(.25, (now - self._at) * 60))  # in 60ths of a second, so it looks the same at any frame rate
        self._at = now
        up, down = 1 - .45 ** n, 1 - .89 ** n
        for i in range(16):
            v = max(0.0, min(1.0, (got[i] + 52 + i * 1.1) / 46)) if got else 0.0
            v *= v
            self.bands[i] += (v - self.bands[i]) * (up if v > self.bands[i] else down)
        low = max(self.bands[0], self.bands[1], self.bands[2])
        if low > self.mean * 1.28 + .05 and now - self.beat_at > .30:
            self.beat_at, self.beat = now, min(1.0, .25 + low)
        self.mean += (low - self.mean) * (1 - .955 ** n)
        self.bass += (low - self.bass) * (1 - (.6 if low > self.bass else .88) ** n)
        t = now - self.beat_at
        return self.bands, self.bass, 2.0 + t * 15.0, self.beat * .8 * max(0.0, 1 - t / 1.1)


class StageScene(QOpenGLWidget):
    """The moving picture. `above`: seen from high above, for the map."""
    failed = Signal(str)

    def __init__(self, player, above: bool = False):
        super().__init__()
        f = QSurfaceFormat(QSurfaceFormat.defaultFormat())
        f.setDepthBufferSize(24)
        f.setSamples(4)
        self.setFormat(f)
        self.player, self.above = player, above
        self.pulse = Pulse(player)
        self.scale = 1.0
        self.error = ""
        self._scene: saver.Scene | None = None
        self._fbo: QOpenGLFramebufferObject | None = None
        self._view = ABOVE if above else 1.0
        self.director = shots.Director((lambda p, calm: saver.Scene.camera(p, ABOVE, calm)) if above else None)
        self._tint: list[float] = [.5, .5, .5]
        self._tint_to: tuple | None = None
        self._tinted = 0.0
        self._wave_at, self._wave_by = -9.0, 0.0
        self._lift = 0.0
        self._t = 20.0 + random.random() * saver.LOOP
        self._last = time.perf_counter()
        self._frames = self._slow = 0
        self._shown_at = 0.0
        self.moving = False          # it's being put somewhere else in the window
        self._a: tuple | None = None # what it was seen like: the middle on the screen, and its size; None: as usual
        self._b: tuple | None = None
        self._glide, self._takes = 0.0, 0.0
        self._timer = QTimer(self, interval=16, timeout=self._tick)
        self._timer.setTimerType(Qt.PreciseTimer)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.setAccessibleName("Stage")

    def showEvent(self, e):
        super().showEvent(e)
        if not self.moving:
            self._shown_at = self._last = time.perf_counter()
            self._frames = self._slow = 0
        self._timer.start(33 if access.calm() or saver._on_battery() else 16)

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def _tick(self):
        w = self.window()
        if w.isMinimized():
            return
        if access.calm() and not self.player.playing and time.perf_counter() - self._shown_at > 3:
            return  # it stands still
        self.update()

    def colour(self, c: QColor | None):
        """The lights take on this colour, or go back to their own."""
        self._tint_to = (c.redF(), c.greenF(), c.blueF()) if c is not None and c.isValid() else None

    def wave(self, strength: float = 1.7):
        """A wave of light goes out through the field, and the pillars rise to it, softly."""
        if not access.calm():
            self._wave_at, self._wave_by = time.perf_counter(), strength

    # ---- when it changes its size, what's seen stays where it was and glides from there
    @staticmethod
    def _as_seen(x: float, y: float, w: float, h: float) -> tuple:
        return x + w / 2, y + h / 2, h / (2 * math.tan(math.radians(23.0 if w >= h else 31.0)))

    def _own(self) -> tuple:
        o = self.mapToGlobal(QPoint(0, 0))
        return self._as_seen(o.x(), o.y(), max(1, self.width()), max(1, self.height()))

    def seen(self) -> tuple:
        """Where on the screen the middle of what's seen is, and how large it is."""
        if self._a is None:
            return self._own()
        x = (time.perf_counter() - self._glide) / self._takes if self._takes > 0 else 0.0
        b = self._b or self._own()
        if x >= 1:
            if self._b is None:
                self._a = None
            return b
        k = max(0.0, x)
        k = k * k * k * (k * (6 * k - 15) + 10)
        a = self._a
        return a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k, a[2] * (b[2] / a[2]) ** k

    def look_from(self, seen: tuple):
        """It's seen like this, whatever its own place and size are, until look_at()."""
        self._a = self._b = seen
        self._takes = 0.0
        self.update()

    def look_at(self, rect, seconds: float):
        """From there to how it would be seen in this part of the screen, or in its own (None)."""
        if seconds <= 0:
            self._a = None if rect is None else self._as_seen(rect.x(), rect.y(), rect.width(), rect.height())
            self._b, self._takes = self._a, 0.0
        else:
            self._a = self.seen()
            self._b = None if rect is None else self._as_seen(rect.x(), rect.y(), max(1, rect.width()), max(1, rect.height()))
            self._glide, self._takes = time.perf_counter(), seconds
        self.update()

    def _lens(self) -> tuple | None:
        if self._a is None:
            return None
        to, own = self.seen(), self._own()
        return to[2] / own[2], 2 * (to[0] - own[0]) / max(1, self.width()), -2 * (to[1] - own[1]) / max(1, self.height())

    def shutdown(self):
        self._timer.stop()
        if self._scene is not None and self.context() is not None:
            self.makeCurrent()
            self._scene.release()
            self._scene = self._fbo = None
            self.doneCurrent()

    def paintGL(self):
        if self._scene is None and not self.error:
            try:
                self._scene = saver.Scene(self.context().functions(), [])
            except Exception as e:
                self.error = str(e) or "?"
                QTimer.singleShot(0, lambda: self.failed.emit(self.error))
        now = time.perf_counter()
        dt, self._last = min(.1, now - self._last), now
        if self._scene is None:
            f = self.context().functions()
            f.glClearColor(.02, .025, .06, 1)
            f.glClear(0x4000)
            return
        calm = access.calm()
        music = self.pulse.step()
        self._t += 0 if calm else dt * (.75 + .5 * music[1])
        dpr = self.devicePixelRatioF()
        w, h = max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr))
        self._measure(dt)
        p = (self._t / saver.LOOP) % 1.0
        if calm:
            music = (music[0], music[1] * .5, 0.0, 0.0)
        w0 = now - self._wave_at
        want = .26 * self._wave_by / 1.7 * max(0.0, 1 - w0 / 1.5) if w0 < 1.5 else 0.0
        self._lift += (want - self._lift) * (1 - math.exp(-dt * 5.0))
        out, strong = music[2], music[3]
        if w0 < .16:                                       # the beat's wave goes first, so the light doesn't jump
            strong *= 1 - w0 / .16
        elif w0 < 2.2:
            x = w0 - .16
            out, strong = .4 + x * 13.0, self._wave_by * saver.smooth(x / .25) * max(0.0, 1 - x / 2.04)
        elif self.pulse.beat_at < self._wave_at + 2.2:     # one that began meanwhile isn't shown in the middle of it
            strong = 0.0
        if self._lift > .002 or w0 < 2.4:
            music = ([min(1.0, b + self._lift * (1 - i / 22)) for i, b in enumerate(music[0])], min(1.0, music[1] + self._lift), out, strong)
        self._tinted += ((1.0 if self._tint_to else 0.0) - self._tinted) * (1 - math.exp(-dt * 2.2))
        if self._tint_to:
            for i in range(3):
                self._tint[i] += (self._tint_to[i] - self._tint[i]) * (1 - math.exp(-dt * 3.5))
        pose = self.director.pose(p, music[1])
        look = (p, self._view, 1.0, 1.0, calm, -1.0, 99.0, music, pose, (tuple(self._tint), self._tinted * .8), self._lens())
        scene, target = self._scene, self.defaultFramebufferObject()
        if self.scale < 1:
            sw, sh = max(1, round(w * self.scale)), max(1, round(h * self.scale))
            if self._fbo is None or self._fbo.width() != sw or self._fbo.height() != sh:
                self._fbo = QOpenGLFramebufferObject(sw, sh, QOpenGLFramebufferObject.Depth)
            self._fbo.bind()
            scene.paint(sw, sh, *look)
            gl = scene.gl
            gl.glBindFramebuffer(0x8D40, target)
            gl.glViewport(0, 0, w, h)
            gl.glBindTexture(saver.GL_TEXTURE_2D, self._fbo.texture())
            gl.glTexParameteri(saver.GL_TEXTURE_2D, 0x2801, 0x2601)
            gl.glTexParameteri(saver.GL_TEXTURE_2D, 0x2800, 0x2601)
            scene.paint_flat(self._fbo.texture(), 1.0)
        else:
            scene.paint(w, h, *look)
        since = now - self._shown_at
        if since < .6:
            scene.black(1 - saver.smooth(since / .6))
        scene.flat.release()
        scene.solid()

    def _measure(self, dt):
        self._frames += 1
        self._slow += dt > 1.9 * self._timer.interval() / 1000
        if self._frames >= 90:
            if self._slow > 50:
                if self.scale > .5:
                    self.scale -= .25
                elif self._timer.interval() < 30:
                    self._timer.setInterval(33)
            self._frames = self._slow = 0


# ---------------------------------------------------------------------- the map
TILE, PITCH, PAD, HEAD, GAP = .80, 1.18, .24, .84, .34     # in places: a cover's size, a row's height, a panel's edge, its head, the room between panels


class Group(NamedTuple):
    """A folder or genre: a panel with a head and its albums."""
    name: str
    x: float
    y: float
    what: object        # what it stands for: ("folder", path) or ("genre", name)
    ids: list
    w: float
    h: float
    cols: int
    key: str


class MapLayout:
    """Where the albums are: on panels, one for each folder or genre, in rows around the middle. Nothing lies over anything else, and
    it's the same every time."""

    def __init__(self):
        self.spots: dict[int, tuple[float, float]] = {}
        self.genres: list[Group] = []
        self.ex = self.ey = 1.0         # from the middle to the edges
        self.of: dict[int, int] = {}    # which group an album is in

    @property
    def reach(self) -> float:
        return max(self.ex, self.ey)

    def build(self, albums: list[tuple], of=None):
        """of: which group an album belongs to, as (key, name, what it stands for); none: its genre"""
        groups: dict[str, list] = {}
        names: dict[str, str] = {}
        what: dict[str, object] = {}
        for a in albums:
            k, name, w = of(a) if of is not None else (fold(a[7]) or "~", a[7] or "Other", ("genre", a[7]) if a[7] else None)
            groups.setdefault(k, []).append(a)
            names.setdefault(k, name)
            what.setdefault(k, w)
        if getattr(of, "ordered", False):  # in the order of their keys (from calm to lively)
            order = sorted(groups, key=lambda k: (k == "~", k))
        else:
            order = sorted(groups, key=lambda k: (k == "~", -len(groups[k]), fold(names[k]), k))
        sizes = [len(groups[k]) for k in order]
        best = None
        area = sum((_wide(n, max(1, round(math.sqrt(n / 1.55)))) + GAP) * (HEAD + max(1, round(math.sqrt(n / 1.55))) * PITCH + GAP) for n in sizes) or 1.0
        for k in range(22):  # how wide the whole is: whatever comes nearest to the window's shape with the least that stays empty
            wide = max(5.2, math.sqrt(area * 1.72) * (.66 + .04 * k))
            rows = _rows(sizes, wide)
            h = sum(r[1] + GAP for r in rows) - GAP if rows else 1.0
            waste = sum(r[3] for r in rows) / max(1.0, sum(r[4] for r in rows))
            last = (sum(rows[-1][5]) + GAP * (rows[-1][0] - 1)) / wide if rows else 1.0
            score = abs(math.log(wide / h / 1.72)) + 1.3 * waste + (.5 * (1 - last) if len(rows) > 1 else 0.0)
            if best is None or score < best[0]:
                best = (score, wide, h, rows)
        self.spots, self.genres, self.of = {}, [], {}
        if best is None or not order:
            self.ex = self.ey = 1.0
            return
        _, wide, high, rows = best
        y, at = -high / 2, 0
        for count_, h, r, _, _, widths in rows:
            x = -(sum(widths) + GAP * (count_ - 1)) / 2
            for w in widths:
                k = order[at]
                items = sorted(groups[k], key=lambda a: (-(a[3] or 0), fold(a[1]), a[0]))
                n = len(items)
                cols = 1 if n == 1 else max(1, min(n, int(w - 2 * PAD + 1e-6)))
                if n > 1:  # no more in a row than the rows below it need
                    cols = max(min(cols, n), 1)
                    while cols > 1 and (n + cols - 2) // (cols - 1) <= r:
                        cols -= 1
                off = -(1 - TILE) / 2      # covers begin where the folder's picture does
                for i, a in enumerate(items):
                    self.spots[a[0]] = (x + PAD + off + i % cols + .5, y + HEAD + i // cols * PITCH + TILE / 2 + .02)
                    self.of[a[0]] = len(self.genres)
                self.genres.append(Group(names[k], x, y, what[k], [a[0] for a in items], w, h, cols, k))
                x += w + GAP
                at += 1
            y += h + GAP
        self.ex, self.ey = max((g.x + g.w for g in self.genres), default=1.0), high / 2


def _wide(n: int, rows: int) -> float:
    """What a panel of so many albums in so many rows needs."""
    return (2.45 if n == 1 else max(2.0, math.ceil(n / rows))) + 2 * PAD


def _rows(sizes: list[int], wide: float) -> list[tuple]:
    """Panels side by side, those of a row all as tall: (how many, height, rows of albums, what stays empty, places, their widths)"""
    out, at = [], 0
    while at < len(sizes):
        best = None
        top = max(1, math.ceil(math.sqrt(sizes[at])) + 2)
        for r in sorted({max(1, round(top * k / 24)) for k in range(1, 25)} | {1, 2, 3}):
            if _wide(sizes[at], r) > wide + 1e-6 and r < sizes[at]:
                continue
            widths, total = [], 0.0
            for n in sizes[at:at + 60]:
                w = _wide(n, r)
                if widths and total + GAP + w > wide + 1e-6:
                    break
                total += w + (GAP if widths else 0.0)
                widths.append(w)
            places = sum(w - 2 * PAD for w in widths) * r
            used = sum(min(n, 1.0 if n > 1 else 1.6) if n == 1 else n for n in sizes[at:at + len(widths)])
            last = at + len(widths) == len(sizes)
            empty = max(0.0, places - used) + (0.0 if last else (wide - total) * r * .8)
            score = empty / max(1.0, places + (0 if last else (wide - total) * r)) + (.015 * r if sizes[at] < 40 else 0.0)
            if best is None or score < best[0]:
                best = (score, r, widths, total, empty, places)
        _, r, widths, total, empty, places = best
        n = len(widths)
        room = wide - total
        if room > 1e-6 and (at + n < len(sizes) or room < wide * .22):  # clean edges: what's left is shared
            widths = [w + room / n for w in widths]
        out.append((n, HEAD + r * PITCH + PAD * .35, r, empty, places, widths))
        at += n
    return out


class StageMap(QWidget):
    """The albums over the scene. Drag to move, wheel to come closer, a click chooses."""
    chosen = Signal(int)
    played = Signal(int)
    menuWanted = Signal(int, object)
    groupChosen = Signal(object, object)   # what it stands for, its albums
    moved = Signal()
    TOP, EDGE = 72, 18                     # kept free: for the box at the top, and all around

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.of = None
        self.beat = 0.0
        self._label = -1
        self._sel_at = self._hover_at = self._born_at = -9.0
        self._ghost: tuple | None = None   # what was there before the panels changed, going
        self._move = QTimer(self, interval=16, timeout=self._moving)
        self._move.setTimerType(Qt.PreciseTimer)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Map of the albums")
        self.albums: list[tuple] = []
        self.by_id: dict[int, tuple] = {}
        self.layout_ = MapLayout()
        self.zoom = self._zoom_to = 1.0
        self.cx = self.cy = self._cx_to = self._cy_to = 0.0
        self.pad = self._pad_to = 0.0      # how much at the right the card takes
        self.fade = self._fade_to = 1.0    # less while the songs of a folder are over it
        self._fader = QTimer(self, interval=15, timeout=self._fade_step)
        self._fader.setTimerType(Qt.PreciseTimer)
        self._faded_at = 0.0
        self.sel = self.hover = 0
        self.found: set[int] | None = None
        self.songs: dict[int, int] = {}
        self._press = None
        self._drawn: dict = {}
        self._thumbs: dict[str, tuple] = {}
        self._touched = False
        self._anim = QTimer(self, interval=16, timeout=self._step)
        self._anim.setTimerType(Qt.PreciseTimer)
        self._stepped = 0.0
        self._speed = [0.0] * 4
        self._wait = QTimer(self, singleShot=True, interval=90, timeout=self._dirty)
        self._kept: QPixmap | None = None      # drawn once, as long as nothing changes
        self._kept_of = None
        self._news = 0
        self._cells: dict[tuple[int, int], list] = {}
        page.covers.ready.connect(self._cover)
        page.player.songChanged.connect(self._dirty)

    def _cover(self, _name):
        if self.isVisible() and not self._wait.isActive():
            self._wait.start()

    def _dirty(self):
        self._news += 1
        self.update()

    def set_albums(self, albums: list[tuple]):
        before = [(g.key, g.ids) for g in self.layout_.genres]
        self.albums = albums
        self.by_id = {a[0]: a for a in albums}
        self.layout_.build(albums, self.of)
        if [(g.key, g.ids) for g in self.layout_.genres] != before and self.isVisible() and not access.calm():
            now = time.perf_counter()      # what was there goes, what's new comes: nothing flies over anything else
            self._ghost = (self._kept.copy(), now) if self._kept is not None and before else None
            self._born_at = now
            self._move.start()
        self._cells = {}
        for a in albums:
            x, y = self.layout_.spots[a[0]]
            self._cells.setdefault((math.floor(x), math.floor(y)), []).append(a)
        self._news += 1
        if self.sel not in self.by_id:
            self.sel = 0
        if not self._touched:
            self.fit(False)
        self.update()

    def set_found(self, ids: set[int] | None):
        self.found = ids
        self._dirty()

    def set_pad(self, px: float, smooth: bool = True):
        """The card is there, or isn't: everything makes room, gliding."""
        if px != self._pad_to:
            self._pad_to = px
            if not smooth or access.calm():
                self.pad = px
            self._go(smooth)

    def show_(self, on: bool):
        """Comes or goes, softly."""
        self._fade_to = 1.0 if on else 0.0
        if access.calm() or not self.isVisible() and not on:
            self.fade = self._fade_to
            self.setVisible(on)
            self.update()
            return
        if on:
            self.setVisible(True)
        if self.fade != self._fade_to:
            self._faded_at = time.perf_counter()
            self._fader.start()

    def _fade_step(self):
        now = time.perf_counter()
        dt, self._faded_at = now - self._faded_at, now
        d = self._fade_to - self.fade
        self.fade = self._fade_to if abs(d) <= dt / .34 else self.fade + math.copysign(dt / .34, d)
        if self.fade == self._fade_to:
            self._fader.stop()
            if not self.fade:
                self.hide()
        self.update()

    # ---- what moves
    BORN, CINEMA = .75, 3.4     # after a click the others step back for a moment, so the world can be seen

    def _back(self) -> float:
        """How much is left of the others."""
        t = time.perf_counter() - self._sel_at
        if not self.sel or t > self.CINEMA or access.calm():
            return 1.0
        x = min(1.0, t / .6) * min(1.0, (self.CINEMA - t) / 1.0)
        return 1 - .5 * x * x * (3 - 2 * x)

    def _come(self, i: int) -> float:
        """How far a panel has come in, 0 to 1."""
        t = time.perf_counter() - self._born_at
        if t > self.BORN + .3:
            return 1.0
        g = self.layout_.genres[i]
        far = math.hypot(g.x + g.w / 2, g.y + g.h / 2) / (math.hypot(self.layout_.ex, self.layout_.ey) + .01)
        x = max(0.0, min(1.0, (t - .10 - .30 * far) / .45))
        return 1 - (1 - x) ** 3

    def _moving(self):
        now = time.perf_counter()
        if self._ghost is not None and now - self._ghost[1] > .35:
            self._ghost = None
        if now - self._born_at > self.BORN + .3 and not (self.sel and now - self._sel_at < self.CINEMA) and now - self._hover_at > .25:
            self._move.stop()
        self._news += 1
        self.update()

    def spot(self, album: int) -> tuple[float, float]:
        return self.layout_.spots[album]

    def base(self) -> float:
        """Pixels of a place when everything is seen."""
        w, h = self.width() - 2 * self.EDGE - self.pad, self.height() - self.TOP - self.EDGE
        return max(2.0, min(190.0, w / (2 * self.layout_.ex), h / (2 * self.layout_.ey)))

    def unit(self) -> float:
        return self.base() * self.zoom

    def middle(self) -> QPointF:
        return QPointF((self.width() - self.pad) / 2, (self.height() + self.TOP - self.EDGE) / 2)

    def most(self) -> float:
        return max(2.0, 280 / self.base())

    def fit(self, smooth: bool = True):
        self._zoom_to, self._cx_to, self._cy_to = 1.0, 0.0, 0.0
        self._touched = False
        self._go(smooth)

    def fly(self, album: int):
        p = self.layout_.spots.get(album)
        if p:
            self._touched = True
            self._zoom_to = max(self.zoom, min(self.most(), 120 / self.base()))
            self._cx_to, self._cy_to = p
            self._go(True)

    def _go(self, smooth):
        if not smooth or access.calm():
            self._anim.stop()
            self._speed = [0.0] * 4
            self.zoom, self.cx, self.cy, self.pad = self._zoom_to, self._cx_to, self._cy_to, self._pad_to
            self.update()
        elif not self._anim.isActive():
            self._stepped = time.perf_counter()
            self._anim.start()

    def _step(self):
        now = time.perf_counter()
        dt, self._stepped = min(.05, now - self._stepped), now
        have = [math.log(self.zoom), self.cx, self.cy, self.pad]
        want = [math.log(self._zoom_to), self._cx_to, self._cy_to, self._pad_to]
        for i in range(4):  # begins and ends softly, at any number of pictures a second, and can be sent elsewhere on the way
            x = 2 / .26 * dt
            e = 1 / (1 + x + .48 * x * x + .235 * x * x * x)
            c = have[i] - want[i]
            t = (self._speed[i] + 2 / .26 * c) * dt
            self._speed[i] = (self._speed[i] - 2 / .26 * t) * e
            have[i] = want[i] + (c + t) * e
        self.zoom, self.cx, self.cy, self.pad = math.exp(have[0]), have[1], have[2], have[3]
        if all(abs(a - b) < lim for a, b, lim in zip(have, want, (.0015, .0015, .0015, .4))) and all(abs(v) < lim for v, lim in zip(self._speed, (.02, .02, .02, 4))):
            self.zoom, self.cx, self.cy, self.pad = self._zoom_to, self._cx_to, self._cy_to, self._pad_to
            self._speed = [0.0] * 4
            self._anim.stop()
        self.update()
        self.moved.emit()

    def px(self, x: float, y: float) -> QPointF:
        u, m = self.unit(), self.middle()
        return QPointF(m.x() + (x - self.cx) * u, m.y() + (y - self.cy) * u)

    def at(self, album: int) -> QPointF:
        return self.px(*self.layout_.spots[album])

    def size_of(self, album: int) -> float:
        """A chosen one is a little larger, but never so much that it touches another."""
        s = self.unit() * TILE
        now = time.perf_counter()
        ease_ = lambda t, d: 1.0 if access.calm() or t > d else (t / d) * (2 - t / d)
        if album == self.sel:
            return s * (1 + .10 * ease_(now - self._sel_at, .3))
        if album == self.hover:
            return s * (1 + .05 * ease_(now - self._hover_at, .16))
        return s

    def _hit(self, p) -> int:
        best, dist = 0, 1e9
        u, m = self.unit(), self.middle()
        x, y = (p.x() - m.x()) / u + self.cx, (p.y() - m.y()) / u + self.cy
        near = [a for i in (-1, 0, 1) for k in (-1, 0, 1) for a in self._cells.get((math.floor(x) + i, math.floor(y) + k), ())]
        for a in near:
            q = self.at(a[0])
            s = self.size_of(a[0]) / 2
            d = max(abs(q.x() - p.x()), abs(q.y() - p.y()))
            if d <= s and d < dist:
                best, dist = a[0], d
        return best

    # ---- mouse and keys
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press = (e.position(), self.cx, self.cy, False)
        elif e.button() == Qt.RightButton:
            a = self._hit(e.position())
            if a:
                self.select(a)
                self.menuWanted.emit(a, e.globalPosition().toPoint())

    def mouseMoveEvent(self, e):
        if self._press is not None:
            p, x, y, moved = self._press
            d = e.position() - p
            if moved or d.manhattanLength() > 8:
                self._press = (p, x, y, True)
                self._touched = True
                u = self.unit()
                self.cx = self._cx_to = max(-self.layout_.ex, min(self.layout_.ex, x - d.x() / u))
                self.cy = self._cy_to = max(-self.layout_.ey, min(self.layout_.ey, y - d.y() / u))
                self._zoom_to = self.zoom
                self._speed[:3] = [0.0] * 3
                if abs(self._pad_to - self.pad) < .5:
                    self._anim.stop()
                self.setCursor(Qt.ClosedHandCursor)
                self.update()
            return
        h = self._hit(e.position())
        g = self._hit_label(e.position()) if not h else -1
        if h != self.hover or g != self._label:
            if h != self.hover and h:
                self._hover_at = time.perf_counter()
                if not access.calm():
                    self._move.start()
            self.hover, self._label = h, g
            a = self.by_id.get(h)
            self.setToolTip(f"{a[1]}\n{a[2]}" if a else self.layout_.genres[g].name if g >= 0 else "")
            self._news += 1
            self.setCursor(Qt.PointingHandCursor if h or g >= 0 else Qt.ArrowCursor)
            self.update()

    def mouseReleaseEvent(self, e):
        p, self._press = self._press, None
        if p is not None and e.button() == Qt.LeftButton:
            if not p[3]:
                a = self._hit(e.position())
                g = self._hit_label(e.position()) if not a else -1
                if a and self.only(a) >= 0:  # all there is in its folder: the folder
                    g = self.only(a)
                if g >= 0:
                    self.choose_group(g)
                else:
                    self.select(a)
            self.setCursor(Qt.ArrowCursor)

    def mouseDoubleClickEvent(self, e):
        a = self._hit(e.position())
        if a and e.button() == Qt.LeftButton:
            self.select(a)
            self.played.emit(a)
        elif not a and self._hit_label(e.position()) < 0:
            self.fit()

    def leaveEvent(self, e):
        self.hover, self._label = 0, -1
        self._news += 1
        self.update()

    def _zoomed(self, z: float, about: QPointF | None = None):
        self._touched = True
        z = max(.6, min(self.most(), z))
        m = self.middle()
        d = (about if about is not None else m) - m
        b = self.base()
        wx, wy = self._cx_to + d.x() / (b * self._zoom_to), self._cy_to + d.y() / (b * self._zoom_to)
        self._zoom_to = z
        self._cx_to, self._cy_to = wx - d.x() / (b * z), wy - d.y() / (b * z)
        self._go(True)

    def wheelEvent(self, e):
        self._zoomed(self._zoom_to * 1.18 ** (e.angleDelta().y() / 120), e.position())

    def select(self, album: int):
        new = album if album in self.by_id else 0
        if new != self.sel and new:
            self._sel_at = time.perf_counter()
            if not access.calm():
                self._move.start()
        self.sel = new
        if self.sel:
            a = self.by_id[self.sel]
            access.announce(self, f"{a[1]}, {a[2]}")
        self.chosen.emit(self.sel)
        self._news += 1
        self.update()

    # ---- the panels
    def panel(self, i: int) -> QRectF:
        g, u = self.layout_.genres[i], self.unit()
        a = self.px(g.x, g.y)
        return QRectF(a.x(), a.y(), g.w * u, g.h * u)

    def head(self, i: int) -> QRectF:
        """What's clicked to choose the whole group."""
        r, u = self.panel(i), self.unit()
        return QRectF(r.x(), r.y(), r.width(), max(26.0, (HEAD - .06) * u))

    def thumb(self, i: int) -> QRectF:
        r, u = self.panel(i), self.unit()
        s = .54 * u
        return QRectF(r.x() + PAD * u, r.y() + .16 * u, s, s)

    def _hit_label(self, p) -> int:
        return next((i for i in range(len(self.layout_.genres)) if self.head(i).contains(p)), -1)

    def only(self, album: int) -> int:
        """The folder this album is alone in, or -1."""
        i = self.layout_.of.get(album, -1)
        g = self.layout_.genres[i] if i >= 0 else None
        return i if g is not None and len(g.ids) == 1 and g.what is not None and g.what[0] == "folder" else -1

    def choose_group(self, i: int):
        if 0 <= i < len(self.layout_.genres):
            g = self.layout_.genres[i]
            access.announce(self, f"{g.name}, {len(g.ids)} albums")
            self.groupChosen.emit(g.what, g.ids)

    def label_at(self, i: int) -> QPointF:
        return self.thumb(i).center()

    def fly_to(self, ids: list[int]):
        """So that all of these are seen: their whole panel."""
        i = self.layout_.of.get(ids[0], -1) if ids else -1
        if i < 0:
            return
        g = self.layout_.genres[i]
        self._touched = True
        b = self.base()
        self._cx_to, self._cy_to = g.x + g.w / 2, g.y + g.h / 2
        w, h = self.width() - self._pad_to - 2 * self.EDGE - 40, self.height() - self.TOP - self.EDGE - 40
        self._zoom_to = max(.8, min(self.most() * .75, w / (g.w * b), h / (g.h * b), 150 / b if b < 150 else 1.0))
        self._go(True)

    def keyPressEvent(self, e):
        d = {Qt.Key_Right: (1, 0), Qt.Key_Left: (-1, 0), Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}.get(e.key())
        if d and self.albums:
            spots = self.layout_.spots
            if not self.sel:
                self.select(min(spots, key=lambda k: math.hypot(spots[k][0] - self.cx, spots[k][1] - self.cy)))
            else:
                x, y = spots[self.sel]
                best, score = 0, 1e9
                for k, (a, b) in spots.items():
                    f, s = (a - x) * d[0] + (b - y) * d[1], abs((a - x) * d[1]) + abs((b - y) * d[0])
                    if k != self.sel and f > .05 and f + s * 2 < score:
                        best, score = k, f + s * 2
                if best:
                    self.select(best)
            self._keep_in_view()
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.sel and e.modifiers() & Qt.ControlModifier and self.layout_.of.get(self.sel, -1) >= 0:
            self.choose_group(self.layout_.of[self.sel])
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.sel:
            self.played.emit(self.sel)
        elif e.key() in (Qt.Key_Plus, Qt.Key_Minus):
            self._zoomed(self._zoom_to * (1.25 if e.key() == Qt.Key_Plus else .8))
        elif e.key() == Qt.Key_Home:
            self.fit()
        else:
            super().keyPressEvent(e)

    def _keep_in_view(self):
        p = self.at(self.sel)
        if not QRectF(self.EDGE, self.TOP, self.width() - self._pad_to - 2 * self.EDGE, self.height() - self.TOP - self.EDGE).adjusted(50, 30, -50, -50).contains(p):
            self._touched = True
            self._cx_to, self._cy_to = self.layout_.spots[self.sel]
            self._go(True)

    def resizeEvent(self, e):
        if not self._touched:
            self.fit(False)

    # ---- drawing
    def paintEvent(self, _e):
        p = QPainter(self)
        now = self.page.player.now()
        playing = now.album_id if now is not None else 0
        dpr = self.devicePixelRatioF()
        key = (self.width(), self.height(), dpr, self.zoom, self.cx, self.cy, self.pad, self._news, self.sel, self.hover, self._label, playing)
        if key != self._kept_of:  # the scene below moves all the time, this doesn't
            self._kept_of = key
            if self._kept is None or self._kept.size() != self.size() * dpr:
                self._kept = QPixmap(self.size() * dpr)
                self._kept.setDevicePixelRatio(dpr)
            self._kept.fill(Qt.transparent)
            q = QPainter(self._kept)
            self._draw(q, playing)
            q.end()
        f = self.fade * self.fade * (3 - 2 * self.fade)
        if f < 1:  # it steps back a little as it goes
            m = self.middle()
            k = .94 + .06 * f
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.translate(m)
            p.scale(k, k)
            p.translate(-m)
        if self._ghost is not None:
            p.setOpacity(f * max(0.0, 1 - (time.perf_counter() - self._ghost[1]) / .3))
            p.drawPixmap(0, 0, self._ghost[0])
        p.setOpacity(f)
        p.drawPixmap(0, 0, self._kept)
        if self.beat > .02 and playing in self.by_id:  # a glow around it, with the beat
            c, s = self.at(playing), self.size_of(playing)
            q = QRectF(c.x() - s / 2, c.y() - s / 2, s, s)
            p.setRenderHint(QPainter.Antialiasing)
            p.setBrush(Qt.NoBrush)
            for k in range(3):
                p.setPen(QPen(QColor(255, 122, 61, round(150 * self.beat / (k + 1))), 2))
                p.drawRoundedRect(q.adjusted(-2 * k - 1, -2 * k - 1, 2 * k + 1, 2 * k + 1), 6 + 2 * k, 6 + 2 * k)

    def around_playing(self):
        """What has to be drawn anew when the beat changes."""
        now = self.page.player.now()
        if now is None or now.album_id not in self.by_id:
            return None
        c, s = self.at(now.album_id), self.size_of(now.album_id) / 2 + 10
        return QRectF(c.x() - s, c.y() - s, 2 * s, 2 * s).toAlignedRect()

    def _cover_of(self, a) -> QPixmap:
        pm = self.page.covers.get(a[4], 360)
        if pm is None:
            pm = self._drawn.get((a[1], a[2]))
            if pm is None:
                if len(self._drawn) > 400:
                    self._drawn.clear()
                pm = self._drawn[(a[1], a[2])] = drawn(a[1], a[2], 160)
        return pm

    def _group_thumb(self, i: int) -> QPixmap:
        """A folder with the covers of what's in it."""
        g = self.layout_.genres[i]
        few = [self.by_id[k] for k in g.ids[:4]]
        pms = [self._cover_of(a) for a in few]
        key = tuple(pm.cacheKey() for pm in pms)
        got = self._thumbs.get(g.key)
        if got is not None and got[0] == key:
            return got[1]
        n = 160
        out = QPixmap(n, n)
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        folder = g.what is not None and g.what[0] == "folder"
        c = QColor(few[0][8]) if few[0][8] else QColor("#8ea6ff")
        h, s, v, _ = c.getHsvF()
        tab = QColor.fromHsvF(max(0.0, h), max(.30, min(.6, s)), .62)
        top = 22 if folder else 0
        if folder:  # its tab and its back
            p.setPen(Qt.NoPen)
            p.setBrush(tab)
            p.drawRoundedRect(QRectF(0, 4, 74, 40), 10, 10)
            p.drawRoundedRect(QRectF(0, 18, n, n - 18), 12, 12)
        box = QRectF(6, top + 10, n - 12, n - top - 16) if folder else QRectF(0, 0, n, n)
        path = QPainterPath()
        path.addRoundedRect(box, 9, 9)
        p.setClipPath(path)
        p.fillRect(box, QColor("#0d0e18"))
        if len(pms) == 1:
            pm = pms[0]
            k = min(pm.width() / box.width(), pm.height() / box.height())
            src = QRectF(0, 0, box.width() * k, box.height() * k)
            src.moveCenter(QRectF(pm.rect()).center())
            p.drawPixmap(box, pm, src)
        else:
            cols, rows = 2, 1 if len(pms) == 2 else 2
            cw, ch = (box.width() - 3) / cols, (box.height() - 3 * (rows - 1)) / rows
            for j, pm in enumerate(pms):
                q = QRectF(box.x() + (j % 2) * (cw + 3), box.y() + (j // 2) * (ch + 3), cw if not (len(pms) == 3 and j == 2) else box.width(), ch)
                k = min(pm.width() / q.width(), pm.height() / q.height())
                src = QRectF(0, 0, q.width() * k, q.height() * k)
                src.moveCenter(QRectF(pm.rect()).center())
                p.drawPixmap(q, pm, src)
        p.setClipping(False)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 46), 2))
        p.drawRoundedRect(box.adjusted(1, 1, -1, -1), 9, 9)
        p.end()
        if len(self._thumbs) > 300:
            self._thumbs.clear()
        self._thumbs[g.key] = (key, out)
        return out

    def _draw(self, p, playing):
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        u = self.unit()
        view = QRectF(self.rect()).adjusted(-20, -20, 20, 20)
        back = self._back()
        place = self.page.browse
        at_place = (place.kind, place.value)
        shown = [i for i in range(len(self.layout_.genres)) if self.panel(i).intersects(view)]
        small = u < 30                     # from far away: the names over the panels, once everything else is drawn
        come = {i: self._come(i) for i in shown}
        for i in shown:
            g, r = self.layout_.genres[i], self.panel(i)
            dim = self.found is not None and self.found.isdisjoint(g.ids)
            on, over = g.what is not None and tuple(g.what) == at_place, i == self._label
            k = come[i]
            if k <= 0:
                continue
            p.setOpacity((.30 if dim else 1.0) * (1 - (1 - back) * .6) * k)
            q = r.translated(0, (1 - k) * 18)
            rad = max(3.0, min(16.0, u * .16))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 70))
            p.drawRoundedRect(q.translated(0, min(8.0, u * .06)), rad, rad)
            grad = QLinearGradient(q.topLeft(), q.bottomLeft())
            grad.setColorAt(0, QColor(20, 22, 42, 214))
            grad.setColorAt(1, QColor(9, 10, 22, 196))
            p.setBrush(grad)
            p.setPen(QPen(QColor(theme.ACCENT) if on else QColor(255, 255, 255, 120 if over else 38), 1.8 if on else 1.2))
            p.drawRoundedRect(q, rad, rad)
            if small:
                continue
            t = self.thumb(i).translated(0, (1 - k) * 18)
            p.drawPixmap(t.adjusted(-2, -2, 2, 2) if over else t, self._group_thumb(i), QRectF(0, 0, 160, 160))
            x = t.right() + .15 * u
            w = q.right() - .16 * u - x
            big = font(max(11.0, min(21.0, u * .20)), QFont.DemiBold)
            p.setFont(big)
            p.setPen(QColor("#ffffff"))
            two = u > 48
            p.drawText(QRectF(x, t.top(), w, t.height() * (.56 if two else 1.0)), int(Qt.AlignLeft | (Qt.AlignBottom if two else Qt.AlignVCenter)), elide(g.name, big, w))
            if two:
                sf = font(max(10.5, min(14.0, u * .13)))
                p.setFont(sf)
                p.setPen(QColor("#b4b8ca"))
                n = sum(self.songs.get(a, 0) for a in g.ids)
                p.drawText(QRectF(x, t.top() + t.height() * .58, w, t.height() * .42), int(Qt.AlignLeft | Qt.AlignTop),
                           elide((f"{len(g.ids):,} albums, " if len(g.ids) > 1 else "") + count(n, "song"), sf, w))
            p.setPen(QPen(QColor(255, 255, 255, 22), 1))
            y = q.y() + (HEAD - .06) * u
            p.drawLine(QPointF(q.x() + PAD * u, y), QPointF(q.right() - PAD * u, y))
        m = self.middle()
        x0, x1 = self.cx - m.x() / u - 1, self.cx + (self.width() - m.x()) / u + 1
        y0, y1 = self.cy - m.y() / u - 1, self.cy + (self.height() - m.y()) / u + 1
        seen = [a for (i, k), items in self._cells.items() if x0 - 1 <= i <= x1 and y0 - 1 <= k <= y1 for a in items]
        for a in seen:
            gi = self.layout_.of[a[0]]
            k = come.get(gi, 1.0)
            if k <= 0:
                continue
            c = self.at(a[0]) + QPointF(0, (1 - k) * 18)
            s = self.size_of(a[0])
            q = QRectF(c.x() - s / 2, c.y() - s / 2, s, s)
            if not q.intersects(view):
                continue
            mine = a[0] in (self.sel, self.hover)
            dim = self.found is not None and a[0] not in self.found
            p.setOpacity((.16 if dim else 1.0) * (1.0 if mine else back) * k)
            if s < 9:
                p.fillRect(q, QColor(a[8] or "#8ea6ff"))
                continue
            if a[0] in (playing, self.sel):
                p.setBrush(Qt.NoBrush)
                for n in range(3):
                    p.setPen(QPen(QColor(255, 122, 61, 70 - 20 * n), 2))
                    p.drawRoundedRect(q.adjusted(-2 * n - 1, -2 * n - 1, 2 * n + 1, 2 * n + 1), 6 + n, 6 + n)
            path = QPainterPath()
            rad = min(6.0, s * .06)
            path.addRoundedRect(q, rad, rad)
            p.save()
            p.setClipPath(path, Qt.IntersectClip)
            pm = self._cover_of(a)
            k2 = min(pm.width(), pm.height())
            src = QRectF(0, 0, k2, k2)
            src.moveCenter(QRectF(pm.rect()).center())
            p.drawPixmap(q, pm, src)
            p.restore()
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(theme.ACCENT) if a[0] in (self.sel, playing) else QColor(255, 255, 255, 120 if a[0] == self.hover else 50), 2.2 if a[0] == self.sel else 1.2))
            p.drawPath(path)
            if u < 58:
                continue
            alone = len(self.layout_.genres[gi].ids) == 1
            nf = font(max(10.5, min(13.0, u * .135)), QFont.DemiBold)
            p.setFont(nf)
            p.setPen(QColor(theme.ACCENT) if a[0] in (self.sel, playing) else QColor("#e6e8f2"))
            if alone:  # what would be empty beside it says what it is
                r = self.panel(gi)
                tx = self.px(self.layout_.spots[a[0]][0] + TILE / 2 + .16, 0).x()
                tw = r.right() - .16 * u - tx
                sf = font(max(10.0, min(13.0, u * .125)))
                top = c.y() - TILE * u / 2
                p.drawText(QRectF(tx, top, tw, u * .44), int(Qt.AlignLeft | Qt.AlignBottom | Qt.TextWordWrap), elide(a[1], nf, tw * (1.7 if u > 90 else 1.0)))
                p.setFont(sf)
                p.setPen(QColor("#b4b8ca"))
                p.drawText(QRectF(tx, top + u * .46, tw, u * .20), int(Qt.AlignLeft | Qt.AlignTop), elide(a[2], sf, tw))
                if a[3]:
                    p.drawText(QRectF(tx, top + u * .64, tw, u * .20), int(Qt.AlignLeft | Qt.AlignTop), str(a[3]))
            else:
                w = u * .94
                p.drawText(QRectF(c.x() - w / 2, c.y() + TILE * u / 2 + u * .06, w, u * .22), int(Qt.AlignHCenter | Qt.AlignTop), elide(a[1], nf, w))
        if small:
            p.setOpacity(1.0)
            f = font(12.5, QFont.DemiBold)
            fm = QFontMetricsF(f)
            for i in shown:
                g, r = self.layout_.genres[i], self.panel(i)
                dim = self.found is not None and self.found.isdisjoint(g.ids)
                if r.width() < 46 or dim or come[i] < .5:
                    continue
                t = elide(g.name, f, r.width() - 22)
                w = fm.horizontalAdvance(t) + 16
                q = QRectF(r.center().x() - w / 2, r.y() + 4, w, 21)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(40, 24, 18, 236) if i == self._label else QColor(8, 9, 20, 226))
                p.drawRoundedRect(q, 5, 5)
                p.setFont(f)
                p.setPen(QColor("#ffffff"))
                p.drawText(q, Qt.AlignCenter, t)
        p.setOpacity(1.0)


__all__ = ["StageScene", "StageMap", "Group"]
