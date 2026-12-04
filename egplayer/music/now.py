"""Now playing, once for each look."""
from __future__ import annotations

import time

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QStackedWidget, QToolButton, QVBoxLayout, QWidget

from .. import equalizer, motion, theme
from ..corner import FULL, SAVER, CornerButton
from .looks import MiniQueue, panel
from .stage import StageScene
from .ui import (BLUE, CoverView, Elided, LyricsView, Meters, MusicBar, PathView, Seek, SignalButton, Spectrum, Switch, Volume, button, clock, font)

LOOKS = ("Library", "Studio", "Stage")


class Controls(QWidget):
    """The row of buttons of Library's and Stage's now playing, the same in both."""

    def __init__(self, page, dim: str = "#d3dbdf"):
        super().__init__()
        pl = self.player = page.player
        c = "#ffffff"
        self.fav = button("heart", "Favourite", 44, 19, c)
        self.fav.setCheckable(True)
        self.fav.clicked.connect(lambda on: pl.now() is not None and pl.favourite([pl.now()], on))
        self.shuffle = button("shuffle", "Shuffle (Ctrl+Shift+H). Right-click for more ways to shuffle", 44, 18, dim)
        self.shuffle.setCheckable(True)
        self.shuffle.clicked.connect(pl.set_shuffle)
        self.shuffle.setContextMenuPolicy(Qt.CustomContextMenu)
        self.shuffle.customContextMenuRequested.connect(lambda at: page.shuffle_menu(self.shuffle.mapToGlobal(at)))
        self.prev, self.nextb = button("prev", "Previous song (Shift+P)", 46, 20, c), button("next", "Next song (Shift+N)", 46, 20, c)
        self.prev.clicked.connect(pl.previous)
        self.nextb.clicked.connect(pl.next)
        self.playb = button("play", "Play (Space)", 60, 24, round_=True)
        self.playb.clicked.connect(pl.toggle)
        self.rep = button("repeat", "Repeat", 44, 18, dim)
        self.rep.setCheckable(True)
        self.rep.clicked.connect(lambda: pl.set_repeat({"off": "all", "all": "one", "one": "off"}[pl.queue.repeat]))
        self.lyr = button("lyrics", "Lyrics (Ctrl+L)", 44, 19, c)
        self.lyr.clicked.connect(page.toggle_lyrics)
        self.queue = button("playlist", "Queue (Q)", 44, 19, c)
        self.queue.clicked.connect(page.toggle_queue)
        self.eq = button("eq", "Equalizer (Shift+E) and sound", 44, 19, c)
        self.eq.clicked.connect(lambda: page.sound_menu(self.eq))
        self.fx = button("enhance", "Enhancements (E)", 44, 19, c)
        self.fx.setCheckable(True)
        self.fx.clicked.connect(page.toggle_fx)
        self.vol = button("volume", "Mute (M)", 44, 19, c)
        self.vol.clicked.connect(lambda: pl.set_muted(not pl.muted))
        self.slider = Volume(pl, 76)
        self.mini = button("mini", "Mini player (W)", 44, 19, c)
        self.mini.clicked.connect(page.miniRequested)
        self.full = button("fullscreen", "Full screen (F)", 44, 19, c)
        self.full.clicked.connect(page.fullRequested)
        l = QHBoxLayout(self)
        l.setContentsMargins(0, 0, 0, 0)
        l.setSpacing(6)
        self.sides = (QWidget(), QWidget())
        a, b = QHBoxLayout(self.sides[0]), QHBoxLayout(self.sides[1])
        for x in (a, b):
            x.setContentsMargins(0, 0, 0, 0)
            x.setSpacing(2)
        a.addWidget(self.fav)
        a.addStretch(1)
        b.addStretch(1)
        for x in (self.lyr, self.queue, self.fx, self.eq, self.vol, self.slider, self.mini, self.full):
            b.addWidget(x)
        l.addWidget(self.sides[0], 1)
        for x in (self.shuffle, self.prev, self.playb, self.nextb, self.rep):
            l.addWidget(x)
        l.addWidget(self.sides[1], 1)
        for s in (pl.songChanged, pl.stateChanged, pl.ratingChanged):
            s.connect(self.refresh)
        pl.settingsChanged.connect(lambda _k: self.refresh())
        self.refresh()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        w = self.width()
        for x, need in ((self.slider, 800), (self.eq, 700), (self.fx, 600), (self.vol, 640), (self.lyr, 560), (self.shuffle, 480), (self.rep, 480), (self.fav, 620)):
            x.setVisible(w >= need)

    def refresh(self):
        self.fx.setChecked(bool(self.player.fx.active()))
        pl, r = self.player, self.player.now()
        on = pl.playing and not pl.paused
        theme.set_button_icon(self.playb, "pause" if on else "play")
        self.playb.setToolTip("Pause (Space)" if on else "Play (Space)")
        self.playb.setAccessibleName("Pause" if on else "Play")
        self.fav.setChecked(bool(r and r.fav))
        theme.set_button_icon(self.fav, "heart_on" if r and r.fav else "heart")
        self.shuffle.setChecked(pl.queue.shuffle)
        self.rep.setChecked(pl.queue.repeat != "off")
        theme.set_button_icon(self.rep, "repeat_one" if pl.queue.repeat == "one" else "repeat")
        theme.set_button_icon(self.vol, "mute" if pl.muted or not pl.volume else "volume")
        self.playb.setEnabled(bool(pl.queue.items))


class About(QWidget):
    """Everything that's known of the song."""

    def __init__(self, page):
        super().__init__()
        self.page = page
        page.player.songChanged.connect(self.update)
        page.player.ratingChanged.connect(self.update)
        self.setAccessibleName("About this song")

    def rows(self):
        r = self.page.player.now()
        if r is None:
            return []
        return [(a, b) for a, b in (("Title", r.title), ("Artist", r.artist), ("Album", r.album), ("Album artist", r.album_artist), ("Composer", r.composer), ("Conductor", r.conductor),
                                    ("Work", r.work), ("Movement", r.movement), ("Genre", r.genre), ("Year", str(r.year) if r.year else ""), ("Song", f"{r.track}" + (f", disc {r.disc}" if r.disc else "") if r.track else ""),
                                    ("Format", r.format + (f", {r.bitrate / 1000:.0f} kbit/s" if r.bitrate else "")), ("Loudness", f"{r.lufs:.1f} LUFS" if r.lufs is not None else ""), ("Peak", f"{r.true_peak:.1f} dB" if r.true_peak is not None else ""),
                                    ("Played", f"{r.plays} times" if r.plays else ""), ("File", r.path)) if b]

    def paintEvent(self, _e):
        p = QPainter(self)
        a, b = font(13), font(15)
        y = 4
        from .ui import elide
        for k, v in self.rows():
            p.setFont(a)
            p.setPen(QColor(255, 255, 255, 160))
            p.drawText(QRectF(0, y, 120, 26), Qt.AlignVCenter, k)
            p.setFont(b)
            p.setPen(QColor("#ffffff"))
            p.drawText(QRectF(126, y, self.width() - 126, 26), Qt.AlignVCenter, elide(v, b, self.width() - 126))
            y += 31


class NowLibrary(QWidget):
    def __init__(self, page):
        super().__init__()
        theme.keep_dark(self)       # over the song's picture: Dark's words and controls in every look
        self.page, pl = page, page.player
        self._bg: QPixmap | None = None
        self._bg_of = None
        self.cover = CoverView(page.covers, radius=6)
        self.title, self.sub = Elided("", 25, QFont.DemiBold, "#ffffff"), Elided("", 15, QFont.Normal, "#c9d2d8")
        self.tags = Elided("", 13, QFont.Normal, "#c9d2d8")
        self.backb = button("back", "Back to your music (Esc)", 44, 18, "#ffffff")
        self.backb.clicked.connect(page.toggle_now)
        self.views = motion.pages(QStackedWidget(), 8)
        self.lyrics = LyricsView(pl, 25)
        self.lyrics.menu.connect(page.lyrics_menu)
        self.lyrics.sought.connect(pl.seek)
        self.queue = MiniQueue(page, clear=True)
        self.about = About(page)
        self.views.addWidget(self.lyrics)
        self.views.addWidget(self.queue)
        self.views.addWidget(self.about)
        self.tabs = []
        tl = QHBoxLayout()
        tl.setSpacing(6)
        for i, t in enumerate(("Lyrics", "Up next", "About")):
            b = QToolButton()
            b.setText(t)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet("QToolButton { border: 0; border-radius: 17px; padding: 8px 16px; color: #e6ebee; background: transparent; font-weight: 600; }"
                            "QToolButton:hover { background: rgba(255,255,255,24); } QToolButton:checked { background: rgba(255,255,255,46); color: #ffffff; } QToolButton:focus { border: 2px solid #ffffff; }")
            b.clicked.connect(lambda _=False, i=i: self.show_view(i))
            self.tabs.append(b)
            tl.addWidget(b)
        tl.addStretch(1)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addStretch(1)
        left.addWidget(self.cover, 100)
        left.addSpacing(8)
        left.addWidget(self.title)
        left.addWidget(self.sub)
        left.addWidget(self.tags)
        left.addStretch(1)
        self.leftw = QWidget()
        left.setContentsMargins(0, 0, 0, 0)
        self.leftw.setLayout(left)
        right = QVBoxLayout()
        right.setSpacing(16)
        right.addLayout(tl)
        right.addWidget(self.views, 1)
        self.rightw = QWidget()
        right.setContentsMargins(0, 0, 0, 0)
        self.rightw.setLayout(right)
        mid = QHBoxLayout()
        mid.setSpacing(56)
        mid.addWidget(self.leftw, 4)
        mid.addWidget(self.rightw, 6)
        self.seek = Seek(True, 46, back="#7f8b93")
        self.seek.sought.connect(pl.seek)
        f = font(13, mono=True)
        self.t0, self.t1 = QLabel("0:00"), QLabel("0:00")
        for t in (self.t0, self.t1):
            t.setFont(f)
            t.setStyleSheet("color: #dfe6ea; background: transparent;")
        self.t0.setMinimumWidth(48)
        self.t0.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.t1.setMinimumWidth(48)
        sl = QHBoxLayout()
        sl.setSpacing(12)
        for x in (self.t0, self.seek, self.t1):
            sl.addWidget(x, 1 if x is self.seek else 0)
        self.controls = Controls(page)
        top = QHBoxLayout()
        top.addWidget(self.backb)
        top.addStretch(1)
        top.addWidget(SignalButton(pl, over=True))
        self.o = QVBoxLayout(self)
        self.o.setContentsMargins(56, 12, 56, 18)
        self.o.setSpacing(10)
        self.o.addLayout(top)
        self.o.addLayout(mid, 1)
        self.o.addLayout(sl)
        self.o.addWidget(self.controls)
        pl.songChanged.connect(self.refresh)
        pl.waveChanged.connect(self.refresh)
        pl.positionChanged.connect(self._pos)
        pl.settingsChanged.connect(lambda _k: self.refresh())
        page.covers.ready.connect(self._cover)
        self.show_view(0)
        self.refresh()

    def show_view(self, i: int):
        self.views.setCurrentIndex(i)
        for k, b in enumerate(self.tabs):
            b.setChecked(k == i)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        w = self.width()
        self.rightw.setVisible(w >= 640)
        m = 56 if w > 1100 else 24
        self.o.setContentsMargins(m, 12, m, 18)
        self._bg = None

    def refresh(self):
        pl, r = self.page.player, self.page.player.now()
        self.cover.set(r.cover if r else "", (r.album or r.title) if r else "", r.artist if r else "")
        self.title.setText(r.title if r else "Nothing plays")
        self.sub.setText(", ".join(x for x in (r.artist, r.album) if x) if r else "")
        q = pl.queue
        self.tags.setText("   ".join(x for x in (r.format, f"Song {q.at + 1:,} of {len(q.items):,}" if len(q.items) > 1 else "", pl.source) if x) if r else "")
        self.seek.set_song(pl.duration, self.page.wave)
        self.t1.setText(clock(pl.duration))
        self._pos(pl.pos)
        key = (r.cover, r.album) if r else None
        if key != self._bg_of:
            self._bg_of, self._bg = key, None
            self.update()

    def _pos(self, t):
        if self.isVisible():
            self.seek.set_pos(t)
            self.t0.setText(clock(t))

    def showEvent(self, e):
        self._pos(self.page.player.pos)

    def _cover(self, name):
        if self._bg_of and name == self._bg_of[0]:
            self._bg = None
            self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        if self._bg is None or self._bg.size() != self.size():
            r = self.page.player.now()
            pm = self.page.covers.get(r.cover, 360) if r is not None else None
            if pm is None and r is not None:
                from .covers import drawn
                pm = drawn(r.album or r.title, r.artist, 200)
            bg = QPixmap(self.size())
            bg.fill(QColor("#10171c"))
            if pm is not None:  # the cover, out of focus: made tiny and large again, twice
                img = pm.toImage()
                for s in (20, 9):
                    img = img.scaled(s, s, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                for s in (48, 220):
                    img = img.scaled(s, s, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                q = QPainter(bg)
                q.setRenderHint(QPainter.SmoothPixmapTransform)
                m = max(self.width(), self.height()) * 1.2
                q.drawImage(QRectF((self.width() - m) / 2, (self.height() - m) / 2, m, m), img)
                g = QLinearGradient(0, 0, 0, self.height())
                g.setColorAt(0, QColor(8, 10, 14, 150))
                g.setColorAt(.6, QColor(8, 10, 14, 165))
                g.setColorAt(1, QColor(8, 10, 14, 215))
                q.fillRect(bg.rect(), g)
                q.end()
            self._bg = bg
        p.drawPixmap(0, 0, self._bg)


class Zoom(QWidget):
    """The sound around the moment that's heard."""

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.setMinimumHeight(60)
        self.setAccessibleName("Waveform, close up")
        self.setAttribute(Qt.WA_OpaquePaintEvent)      # it fills all of itself: what's under it isn't painted with it
        self._at = None
        page.player.positionChanged.connect(self._moved)

    def _moved(self, t: float):
        if self.isVisible() and t != self._at:       # paused, the position is told all the same: nothing moved
            self._at = t
            self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.pick(theme.WELL, theme.FIELD)))
        pl, d = self.page.player, self.page.wave
        w, h = self.width(), self.height()
        if d and pl.duration:
            span = min(pl.duration, 24.0)
            k = len(d) / pl.duration
            bw = max(2.0, w / (span * k))
            first = (pl.pos - span / 2) * k
            i0 = int(first)
            played, ahead = QColor(theme.ACCENT), QColor(theme.pick("#5d5d67", "#c4c4cc"))
            last, half, tall, wide = len(d) - 1, w / 2, (h - 8) / 255, bw * .7
            for i in range(max(0, i0), min(len(d), i0 + int(w / bw) + 3)):
                x = (i - first) * bw
                bh = max(2.0, (d[i] * .75 + d[min(last, i + 1)] * .25) * tall)
                p.fillRect(QRectF(x, (h - bh) / 2, wide, bh), played if x < half else ahead)
        p.fillRect(QRectF(w / 2 - 1, 0, 2, h), QColor(theme.pick("#ffffff", theme.TEXT)))


class Curve(QWidget):
    """The equalizer's curve."""

    def __init__(self, eq):
        super().__init__()
        self.eq = eq
        self.setMinimumHeight(60)
        self.setAccessibleName("Equalizer curve")
        eq.changed.connect(self.update)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.setPen(QColor(theme.BORDER))
        for k in range(1, 4):
            p.drawLine(0, h * k // 4, w, h * k // 4)
        for k in range(1, 6):
            p.drawLine(w * k // 6, 0, w * k // 6, h)
        on = self.eq.on
        grid = equalizer._GRID
        res = equalizer.response(self.eq.bands, grid) if on else [0.0] * len(grid)
        y = lambda v: h / 2 - v / 15 * (h / 2 - 6)
        path = QPainterPath(QPointF(0, y(res[0])))
        for i, v in enumerate(res):
            path.lineTo(QPointF(w * i / (len(res) - 1), y(v)))
        fill = QPainterPath(path)
        fill.lineTo(w, h)
        fill.lineTo(0, h)
        c = QColor(theme.pick(BLUE, "#1a5fc2"))
        c.setAlpha(50 if on else 18)
        p.fillPath(fill, c)
        p.setPen(QPen(QColor(theme.pick(BLUE, "#1a5fc2") if on else theme.TEXT_DIM), 2))
        p.drawPath(path)


class NowStudio(QWidget):
    def __init__(self, page):
        super().__init__()
        self.page, pl = page, page.player
        self.cover = CoverView(page.covers, 116)
        self.title, self.sub = Elided("", 24, QFont.DemiBold), Elided("", 14, QFont.Normal, "TEXT_DIM")
        self.facts = QLabel("")
        self.facts.setTextFormat(Qt.RichText)
        back = button("back", "Back to your music (Esc)", 38, 15)
        back.clicked.connect(page.toggle_now)
        head = QWidget()
        head.setObjectName("studioHead")
        theme.styled(head, lambda: f"QWidget#studioHead {{ background: {theme.PANEL}; border: 1px solid {theme.BORDER}; border-radius: 4px; }}")
        names = QVBoxLayout()
        names.setSpacing(2)
        names.addStretch(1)
        names.addWidget(self.title)
        names.addWidget(self.sub)
        names.addSpacing(8)
        names.addWidget(self.facts)
        names.addStretch(1)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(12, 10, 12, 10)
        hl.setSpacing(16)
        hl.addWidget(back, 0, Qt.AlignTop)
        hl.addWidget(self.cover)
        hl.addLayout(names, 1)
        self.over = Seek(True, 34, back=("#55555e", "#c4c4cc"))
        self.over.sought.connect(pl.seek)
        self.zoom = Zoom(page)
        ww = QWidget()
        wl = QVBoxLayout(ww)
        wl.setContentsMargins(12, 10, 12, 10)
        wl.setSpacing(8)
        wl.addWidget(self.zoom, 1)
        wl.addWidget(self.over)
        self.spec = Spectrum(pl, 56)
        self.lyrics = LyricsView(pl, 16)
        self.lyrics.themed = True
        self.lyrics.menu.connect(page.lyrics_menu)
        self.lyrics.sought.connect(pl.seek)

        def padded(w):
            x = QWidget()
            l = QVBoxLayout(x)
            l.setContentsMargins(12, 8, 12, 8)
            l.addWidget(w)
            return x
        eqb = QPushButton("Open")
        eqb.setFixedHeight(24)
        eqb.clicked.connect(page.equalizerRequested)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(panel("Spectrum", padded(self.spec)), 3)
        if pl.eq is not None:
            row.addWidget(panel("Equalizer", padded(Curve(pl.eq)), right=eqb), 2)
        row.addWidget(panel("Lyrics", padded(self.lyrics)), 2)
        self.path = PathView(pl, across=True)
        self.path.setFixedHeight(52)
        left = QVBoxLayout()
        left.setSpacing(10)
        left.addWidget(head)
        left.addWidget(panel("Waveform", ww), 3)
        left.addLayout(row, 4)
        p3 = panel("Signal path", padded(self.path), stretch=False, fold={"qs": page.qs, "key": "music/open_path", "summary": lambda: pl.signal_word()[0]})
        for s in (pl.songChanged, pl.stateChanged):
            s.connect(p3.head.update)
        pl.settingsChanged.connect(lambda _k: p3.head.update())
        self.path_panel = p3
        left.addWidget(p3)
        right = QVBoxLayout()
        right.setSpacing(10)
        p1 = panel("Levels", padded(Meters(pl)), stretch=False)
        right.addWidget(p1)
        right.addWidget(panel("Up next", MiniQueue(page)), 1)
        self.side = QWidget()
        right.setContentsMargins(0, 0, 0, 0)
        self.side.setLayout(right)
        self.side.setFixedWidth(300)
        mid = QHBoxLayout()
        mid.setContentsMargins(10, 10, 10, 10)
        mid.setSpacing(10)
        mid.addLayout(left, 1)
        mid.addWidget(self.side)
        self.bar = MusicBar(page, "studio")
        o = QVBoxLayout(self)
        o.setContentsMargins(0, 0, 0, 0)
        o.setSpacing(0)
        o.addLayout(mid, 1)
        o.addWidget(self.bar)
        pl.songChanged.connect(self.refresh)
        pl.waveChanged.connect(self.refresh)
        theme.notifier.changed.connect(self.refresh)
        pl.positionChanged.connect(lambda t: self.isVisible() and self.over.set_pos(t))
        self.refresh()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.side.setVisible(self.width() >= 1000)

    def refresh(self):
        pl, r = self.page.player, self.page.player.now()
        self.cover.set(r.cover if r else "", (r.album or r.title) if r else "", r.artist if r else "")
        self.title.setText(r.title if r else "Nothing plays")
        self.sub.setText(", ".join(str(x) for x in (r.artist, r.album, r.year) if x) if r else "")
        self.over.set_song(pl.duration, self.page.wave)
        facts = []
        if r is not None:
            for a, b in (("Format", r.format), ("Loudness", f"{r.lufs:.1f} LUFS" if r.lufs is not None else ""), ("Peak", f"{r.true_peak:.1f} dB" if r.true_peak is not None else ""), ("Tempo", f"{r.bpm or r.abpm:.0f} BPM" if r.bpm or r.abpm else ""), ("Key", r.mkey or r.akey or ""),
                         ("Bit rate", f"{r.bitrate / 1000:,.0f} kbit/s" if r.bitrate else ""), ("Channels", str(r.channels or ""))):
                if b:
                    facts.append(f'<td style="padding-right:24px"><span style="color:{theme.TEXT_DIM};font-size:12px">{a}</span><br><span style="font-family:Consolas;font-size:15px">{b}</span></td>')
        self.facts.setText("<table><tr>" + "".join(facts) + "</tr></table>" if facts else "")
        self.zoom.update()


class NowStage(QWidget):
    """The moving scene, the lyrics over it. The controls go when the mouse is still, or with a click beside them."""
    HIDE = 2.0
    bare = None          # while it's the screen saver

    def __init__(self, page):
        super().__init__()
        theme.keep_dark(self)
        self.page, pl = page, page.player
        self.scene = StageScene(pl)
        self.scene.failed.connect(page.stage_failed)
        self.scene.setMouseTracking(True)
        o = QVBoxLayout(self)
        o.setContentsMargins(0, 0, 0, 0)
        o.addWidget(self.scene)
        self.lyrics = LyricsView(pl, 30, stage=True)
        self.lyrics.menu.connect(page.lyrics_menu)
        self.lyrics.setParent(self.scene)
        self.lyrics.sought.connect(pl.seek)
        # ---- the top
        self.top = QWidget(self.scene)
        back = button("back", "Back to your music (Esc)", 48, 20, "#ffffff")
        back.clicked.connect(page.toggle_now)
        self.switch = Switch(LOOKS, clear=True, h=32)
        self.switch.chosen.connect(page.set_look)
        tl = QHBoxLayout(self.top)
        tl.setContentsMargins(30, 22, 30, 0)
        tl.setSpacing(14)
        tl.addWidget(back)
        tl.addStretch(1)
        self.signal = SignalButton(pl, over=True)
        tl.addWidget(self.signal)
        tl.addWidget(self.switch)
        self.saver, self.full = CornerButton(SAVER, True, 38), CornerButton(FULL, True, 38)
        self.saver.clicked.connect(page.saverRequested)
        self.full.clicked.connect(page.fullRequested)
        tl.addWidget(self.saver)
        tl.addWidget(self.full)
        # ---- the bottom
        self.low = Shade(self.scene)
        self.cover = CoverView(page.covers, 96)
        self.title, self.sub = Elided("", 27, QFont.DemiBold, "#ffffff"), Elided("", 16, QFont.Normal, "#d0d4e4")
        names = QVBoxLayout()
        names.setSpacing(2)
        names.addStretch(1)
        names.addWidget(self.title)
        names.addWidget(self.sub)
        h = QHBoxLayout()
        h.setSpacing(20)
        h.addWidget(self.cover, 0, Qt.AlignBottom)
        h.addLayout(names, 1)
        self.seek = Seek(False, 20, back="#4a4c5c")
        self.seek.sought.connect(pl.seek)
        self.t0, self.t1 = QLabel(""), QLabel("")
        for t in (self.t0, self.t1):
            t.setFont(font(13, mono=True))
            t.setStyleSheet("color: #ffffff; background: transparent;")
            t.setMinimumWidth(46)
        s = QHBoxLayout()
        s.setSpacing(12)
        for x in (self.t0, self.seek, self.t1):
            s.addWidget(x, 1 if x is self.seek else 0)
        self.controls = Controls(page, "#c3c7da")
        ll = QVBoxLayout(self.low)
        ll.setContentsMargins(40, 60, 40, 22)
        ll.setSpacing(12)
        ll.addLayout(h)
        ll.addLayout(s)
        ll.addWidget(self.controls)
        self._seen = time.monotonic()
        self._from = None
        self._timer = QTimer(self, interval=120, timeout=self._check)
        self.scene.installEventFilter(self)
        for w in (self.top, self.low, self.lyrics):
            w.installEventFilter(self)
            w.setMouseTracking(True)
        pl.songChanged.connect(self.refresh)
        pl.songChanged.connect(self._on_new)
        pl.positionChanged.connect(self._pos)
        pl.settingsChanged.connect(lambda _k: self.refresh())
        self._angle_at = time.monotonic()
        self.refresh()

    ANGLE = 28.0   # seconds a camera angle stays, then it goes with the next beat

    def _on_new(self):
        """Another song: another angle, and the colour of its album."""
        r = self.page.player.now()
        if r is None or not self.isVisible():
            return
        c = QColor(r.color) if r.color else QColor()
        self.scene.colour(c if c.isValid() else None)
        self.scene.wave(1.5)
        self.scene.director.next()
        self._angle_at = time.monotonic()

    def _turn(self):
        pu, t = self.scene.pulse, time.monotonic() - self._angle_at
        pl = self.page.player
        if pl.playing and not pl.paused and t > self.ANGLE and (time.perf_counter() - pu.beat_at < .15 or t > self.ANGLE + 8):
            self.scene.director.next(3.6)
            self._angle_at = time.monotonic()

    def refresh(self):
        pl, r = self.page.player, self.page.player.now()
        self.cover.set(r.cover if r else "", (r.album or r.title) if r else "", r.artist if r else "")
        self.title.setText(r.title if r else "Nothing plays")
        self.sub.setText(", ".join(x for x in (r.artist, r.album) if x) if r else "")
        self.seek.set_song(pl.duration, b"")
        self._pos(pl.pos)

    def _pos(self, t):
        if self.isVisible():
            self.seek.set_pos(t)
            self.t0.setText(clock(t))
            self.t1.setText("-" + clock(max(0.0, self.page.player.duration - t)))

    def back_from_bare(self):
        self._show()
        self.refresh()

    def _place(self):
        if self.bare is not None:
            return
        w, h = self.scene.width(), self.scene.height()
        lh = self.low.sizeHint().height()
        for b in (self.saver, self.full):
            b.set_small(w < 1100)
        self.top.setGeometry(0, 0, w, 84)
        self.low.setGeometry(0, h - lh, w, lh)
        y0 = 84
        self.lyrics.setGeometry(int(w * .08), y0, int(w * .84), max(80, h - y0 - lh + 46))
        self.lyrics.size = max(20, min(44, h / 26))
        self.lyrics._width = 0
        self.low.raise_()
        self.top.raise_()

    def showEvent(self, e):
        super().showEvent(e)
        self.switch.set(2)
        self._place()
        self._show()
        self._timer.start()
        self._pos(self.page.player.pos)
        QTimer.singleShot(0, self._on_new)

    def hideEvent(self, e):
        self._timer.stop()
        self.unsetCursor()
        super().hideEvent(e)
        if self.bare is not None and not e.spontaneous():
            QTimer.singleShot(0, self, lambda: self.bare is not None and self.bare.end(True))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place()

    def _show(self):
        if self.bare is not None:
            return
        self._seen, self._from = time.monotonic(), None
        if not self.low.isVisibleTo(self.scene):
            self.low.show()
            self.top.show()
        self.scene.unsetCursor()

    def _hide(self, at=None):
        self._from = at
        self.low.hide()
        self.top.hide()
        self.scene.setCursor(Qt.BlankCursor)

    def _check(self):
        from PySide6.QtWidgets import QApplication
        f = QApplication.focusWidget()
        keyboard = f is not None and (self.low.isAncestorOf(f) or self.top.isAncestorOf(f))
        busy = QApplication.mouseButtons() != Qt.NoButton or QApplication.activePopupWidget() is not None or self.page.queue_panel_open()
        if busy:
            self._seen = time.monotonic()
        if self.bare is None and self.low.isVisibleTo(self.scene) and time.monotonic() - self._seen > (10 if keyboard else self.page.hide_after()):
            from PySide6.QtGui import QCursor
            self._hide(QCursor.pos())
        self._turn()

    def eventFilter(self, o, e):
        t = e.type()
        if t == QEvent.Resize and o is self.scene:
            self._place()
        elif t == QEvent.MouseMove:
            at = e.globalPosition().toPoint()
            if self._from is None or (at - self._from).manhattanLength() > 16:
                self._show()
        elif t == QEvent.MouseButtonRelease and e.button() == Qt.LeftButton:
            if o in (self.low, self.top) and self.low.isVisibleTo(self.scene):  # a click beside the controls
                self._hide(e.globalPosition().toPoint())
                return True
            if o is self.scene or o is self.lyrics and self.lyrics._hit(e.position().y()) < 0:
                self.page.player.toggle()
                self._show()
                return o is self.lyrics
        elif t == QEvent.MouseButtonPress and o in (self.low, self.top):
            return True
        elif t == QEvent.MouseButtonDblClick and o in (self.scene, self.lyrics) and e.button() == Qt.LeftButton:
            self.page.fullRequested.emit()
            return True
        elif t in (QEvent.KeyPress, QEvent.FocusIn) and o in (self.low, self.top):
            self._show()
        return False


class Shade(QWidget):
    """Darker towards the bottom, so the writing on it can be read."""

    def paintEvent(self, _e):
        p = QPainter(self)
        g = QLinearGradient(0, 0, 0, self.height())
        g.setColorAt(0, QColor(5, 6, 16, 0))
        g.setColorAt(.35, QColor(5, 6, 16, 150))
        g.setColorAt(1, QColor(5, 6, 16, 236))
        p.fillRect(self.rect(), g)
