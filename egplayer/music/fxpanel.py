"""The panel with the enhancements: all of them, the ones in use, and sets of them."""
from __future__ import annotations

import math

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QPushButton, QScrollArea, QSlider, QStackedWidget, QStyle, QStyledItemDelegate, QToolButton, QVBoxLayout, QWidget)

from .. import access, motion, slidepanel, theme
from . import enhance as fx
from .tags import fold
from .ui import button, count, elide, font

KEY = Qt.UserRole


def switch(p: QPainter, r: QRectF, on: bool):
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(theme.ACCENT if on else theme.OFF))
    p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
    p.setBrush(QColor("#ffffff"))
    d = r.height() - 4
    p.drawEllipse(QRectF(r.right() - d - 2 if on else r.left() + 2, r.top() + 2, d, d))


class FxDelegate(QStyledItemDelegate):
    def __init__(self, panel, view):
        super().__init__(view)
        self.panel = panel

    def sizeHint(self, o, ix):
        return QSize(100, 48 if ix.data(KEY) else 30)

    def paint(self, p, o, ix):
        key = ix.data(KEY)
        r = QRectF(o.rect)
        p.setRenderHint(QPainter.Antialiasing)
        if not key:  # the head of a category
            p.setFont(font(11))
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(r.adjusted(14, 6, -10, 0), int(Qt.AlignLeft | Qt.AlignVCenter), str(ix.data()))
            return
        e, f = fx.find(key), self.panel.fx
        item = f.get(key)
        on = item is not None and item.on
        if o.state & (QStyle.State_Selected | QStyle.State_MouseOver) or on:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.SELECT) if on else QColor(theme.PANEL_2))
            p.drawRoundedRect(r.adjusted(4, 1, -4, -1), 5, 5)
        if o.state & QStyle.State_Selected and self.parent().hasFocus():
            p.setPen(QPen(QColor(theme.ACCENT), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(4.5, 1.5, -4.5, -1.5), 5, 5)
        switch(p, QRectF(r.left() + 14, r.center().y() - 8, 30, 16), on)
        star = key in f.favourites
        w = r.width() - 60 - 40
        b = font(13, QFont.DemiBold)
        p.setFont(b)
        p.setPen(QColor(theme.TEXT))
        p.drawText(QRectF(r.left() + 56, r.top() + 6, w, 19), int(Qt.AlignVCenter), elide(e.name, b, w))
        s = font(12)
        p.setFont(s)
        p.setPen(QColor(theme.TEXT_DIM))
        p.drawText(QRectF(r.left() + 56, r.top() + 24, w, 18), int(Qt.AlignVCenter), elide(e.text, s, w))
        p.setFont(theme.icon_font(14))
        p.setPen(QColor(theme.ACCENT) if star else QColor(255, 255, 255, 60) if theme.dark() else QColor(0, 0, 0, 70))
        p.drawText(QRectF(r.right() - 42, r.top(), 34, r.height()), Qt.AlignCenter, theme.ICONS["star_on" if star else "star"])


class FxList(QListWidget):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.setItemDelegate(FxDelegate(panel, self))
        self.setAccessibleName("Enhancements")
        self.setFrameShape(QFrame.NoFrame)
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setStyleSheet("QListWidget { background: transparent; border: 0; outline: 0; }")

    def mouseReleaseEvent(self, e):
        it = self.itemAt(e.position().toPoint())
        key = it.data(KEY) if it is not None else None
        super().mouseReleaseEvent(e)
        if key and e.button() == Qt.LeftButton:
            x = e.position().x()
            r = self.visualItemRect(it)
            if x > r.right() - 44:
                self.panel.star(key)
            elif x < r.left() + 52 or self.panel.fx.get(key) is None or not self.panel.fx.get(key).on:
                self.panel.toggle_one(key)
            self.panel.choose(key)

    def keyPressEvent(self, e):
        it = self.currentItem()
        key = it.data(KEY) if it is not None else None
        if key and e.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.panel.toggle_one(key)
            self.panel.choose(key)
        elif key and e.key() in (Qt.Key_Asterisk, Qt.Key_F):
            self.panel.star(key)
        else:
            super().keyPressEvent(e)


class Knob(QSlider):
    """A slider for one setting; a double click puts it back."""

    def __init__(self, panel, key: str, i: int):
        super().__init__(Qt.Horizontal)
        self.panel, self.key, self.i = panel, key, i
        self.s = fx.find(key).sliders[i]
        self.setRange(0, 1000)
        self.setPageStep(50)
        self.setSingleStep(10)
        self.setAccessibleName(self.s.name)
        self.valueChanged.connect(lambda v: panel.fx.set_value(key, i, self.to(v)))

    def to(self, v: int) -> float:
        s, x = self.s, v / 1000
        if s.log:
            return s.low * (s.high / s.low) ** x
        y = s.low + (s.high - s.low) * x
        return float(round(y)) if s.whole else y

    def show_value(self, y: float):
        s = self.s
        x = math.log(max(y, 1e-9) / s.low) / math.log(s.high / s.low) if s.log else (y - s.low) / (s.high - s.low)
        self.blockSignals(True)
        self.setValue(round(max(0.0, min(1.0, x)) * 1000))
        self.blockSignals(False)

    def mouseDoubleClickEvent(self, e):
        self.panel.fx.set_value(self.key, self.i, self.s.default)

    def wheelEvent(self, e):
        if self.hasFocus():
            super().wheelEvent(e)
        else:
            e.ignore()  # the list scrolls


class Card(QFrame):
    """One that's in use (or chosen), with its settings."""

    def __init__(self, panel, key: str, movable: bool):
        super().__init__()
        self.panel, self.key = panel, key
        e = fx.find(key)
        self.setObjectName("fxCard")
        theme.styled(self, lambda: f"QFrame#fxCard {{ background: {theme.PANEL_2}; border: 1px solid {theme.BORDER}; border-radius: 6px; }}")
        self.on = QCheckBox(fx.title_of(key))
        self.on.setFont(font(13, QFont.DemiBold))
        self.on.clicked.connect(self._on)
        h = QHBoxLayout()
        h.setSpacing(2)
        h.addWidget(self.on, 1)
        if movable:
            for text, tip, by in (("▲", "Earlier", -1), ("▼", "Later", 1)):
                b = QToolButton()
                b.setText(text)
                b.setToolTip(tip)
                b.setAccessibleName(f"{tip}: {e.name}")
                b.setAutoRaise(True)
                b.setFixedSize(24, 24)
                b.clicked.connect(lambda _=False, by=by: panel.fx.move(key, by))
                h.addWidget(b)
        r = QToolButton()
        r.setText("↺")
        r.setToolTip("Settings as they come")
        r.setAccessibleName(f"Settings as they come: {e.name}")
        r.setAutoRaise(True)
        r.setFixedSize(24, 24)
        r.clicked.connect(lambda: panel.fx.reset(key))
        h.addWidget(r)
        if movable:
            x = button("close", "Remove", 24, 9)
            x.clicked.connect(lambda: panel.fx.remove(key))
            h.addWidget(x)
        l = QVBoxLayout(self)
        l.setContentsMargins(10, 7, 8, 8)
        l.setSpacing(3)
        l.addLayout(h)
        self.knobs: list[tuple[Knob, QLabel]] = []
        self.summary = None
        if e.pro:   # a processor for engineers: its settings are in the Processors window
            self.summary = QLabel("")
            self.summary.setWordWrap(True)
            self.summary.setProperty("dim", True)
            l.addWidget(self.summary)
            o = QPushButton("Open in Processors")
            o.setToolTip("Its settings and curve, in the engineer's view (Ctrl+Shift+R)")
            o.clicked.connect(lambda: panel.page.show_processors(key))
            row = QHBoxLayout()
            row.addWidget(o)
            row.addStretch(1)
            l.addLayout(row)
        for i, s in enumerate([] if e.pro else e.sliders):
            k, v, n = Knob(panel, key, i), QLabel(""), QLabel(s.name)
            n.setProperty("dim", True)
            n.setFixedWidth(84)
            v.setFixedWidth(72)
            v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            v.setFont(font(12, mono=True))
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(n)
            row.addWidget(k, 1)
            row.addWidget(v)
            l.addLayout(row)
            self.knobs.append((k, v))
        self.found = None
        if key == fx.REMASTER or key in fx.STEM_KEYS:   # what it found in the song playing, or how its stems stand
            self.found = QLabel("")
            self.found.setWordWrap(True)
            self.found.setProperty("dim", True)
            self.found.setAccessibleName("What Remaster does with this song" if key == fx.REMASTER else
                                         "How this song stands with its stems")
            l.addWidget(self.found)
        self.file = None
        if e.file:
            self.file = QPushButton("Choose a file…")
            self.file.clicked.connect(lambda: panel.choose_file(key))
            l.addWidget(self.file)
        if not movable:
            t = QLabel(e.text)
            t.setWordWrap(True)
            t.setProperty("dim", True)
            l.addWidget(t)
        self.refresh()

    def _on(self, on):
        f = self.panel.fx
        if f.get(self.key) is None:
            self.panel.toggle_one(self.key)
        else:
            f.set_on(self.key, on)

    def refresh(self):
        x = self.panel.fx.get(self.key)
        self.on.setChecked(x is not None and x.on)
        vals = x.values if x is not None else fx.find(self.key).defaults()
        for (k, v), y in zip(self.knobs, vals):
            k.setEnabled(x is not None)
            k.show_value(y)
            v.setText(k.s.text(y))
        if self.summary is not None:
            self.summary.setText(fx.summary(self.key, vals))
        self.refresh_found()
        if self.file is not None:
            name = x.file.replace("/", "\\").rpartition("\\")[2] if x is not None and x.file else ""
            self.file.setText(name or "Choose a file…")
            self.file.setEnabled(x is not None)

    def refresh_found(self):
        if self.found is not None:
            self.found.setText(self.panel.remaster_words() if self.key == fx.REMASTER else self.panel.stems_words(self.key))


class FxPanel(slidepanel.SlidePanel):
    _timer = None       # it's hidden before there is one

    def __init__(self, page):
        super().__init__(page, "musicFx", 470)
        self.page, self.player = page, page.player
        self.fx: fx.Enhancements = page.player.fx
        theme.styled(self, lambda: f"QFrame#musicFx {{ background: {theme.PANEL}; border-left: 1px solid {theme.BORDER}; }}")
        title = QLabel("Enhancements")
        title.setFont(font(16, QFont.DemiBold))
        self.info = QLabel("")
        self.info.setProperty("dim", True)
        close = button("close", "Close (E)", 32, 12)
        close.clicked.connect(self.close_panel)
        top = QHBoxLayout()
        top.addWidget(title)
        top.addWidget(self.info)
        top.addStretch(1)
        top.addWidget(close)
        self.all_on = QCheckBox("On")
        self.all_on.setToolTip("All of them, at once")
        self.all_on.clicked.connect(self.fx.set_all)
        self.match = QCheckBox("Same loudness")
        self.match.setToolTip("Keeps it as loud as without, so it's judged by how it sounds, not by how loud it is")
        self.match.clicked.connect(self.fx.set_match)
        self.without = QPushButton("Without")
        self.without.setToolTip("Hold it down to hear how it was")
        self.without.pressed.connect(lambda: self.fx.set_bypass(True))
        self.without.released.connect(lambda: self.fx.set_bypass(False))
        clear = QPushButton("None")
        clear.setToolTip("Takes all of them away")
        clear.clicked.connect(self.fx.clear)
        pro = QPushButton("Processors…")
        pro.setToolTip("Every processor with its real settings and units, curves to drag, undo, chains (Ctrl+Shift+R)")
        pro.clicked.connect(lambda: page.show_processors(self._key if self.tab == 0 else ""))
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self.all_on)
        row.addWidget(self.match)
        row.addStretch(1)
        row.addWidget(self.without)
        row.addWidget(clear)
        row.addWidget(pro)
        self.tabs: list[QToolButton] = []
        tabs = QHBoxLayout()
        tabs.setSpacing(3)
        for i, t in enumerate((f"All {len(fx.ALL)}", "In use", "Sets")):
            b = QToolButton()
            b.setText(t)
            b.setCheckable(True)
            b.setAutoExclusive(True)
            theme.styled(b, lambda: f"QToolButton {{ border: 0; border-radius: 5px; padding: 6px 14px; font-weight: 600; color: {theme.TEXT_DIM}; }} QToolButton:checked {{ color: {theme.TEXT}; background: {theme.PANEL_2}; }}"
                            f"QToolButton:hover {{ color: {theme.TEXT}; }} QToolButton:focus {{ border: 1px solid {theme.ACCENT}; }}")
            b.clicked.connect(lambda _=False, i=i: self.show_tab(i))
            self.tabs.append(b)
            tabs.addWidget(b)
        tabs.addStretch(1)
        # ---- all
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find: warm, hall, voice, headphones…")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Find an enhancement")
        self.search.textChanged.connect(lambda _t: self.fill())
        self.cat = QComboBox()
        self.cat.setAccessibleName("Kind")
        self.cat.addItem("All kinds", "")
        self.cat.addItem("★ Favourites", "*")
        for c in fx.CATEGORIES:
            self.cat.addItem(f"{c} ({sum(e.category == c for e in fx.ALL)})", c)
        self.cat.activated.connect(lambda _i: self.fill())
        find = QHBoxLayout()
        find.addWidget(self.search, 1)
        find.addWidget(self.cat)
        self.list = FxList(self)
        self.list.currentItemChanged.connect(lambda it, _o: it is not None and it.data(KEY) and self.choose(it.data(KEY)))
        self.tune = QVBoxLayout()
        self.card: Card | None = None
        a = QWidget()
        al = QVBoxLayout(a)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(8)
        al.addLayout(find)
        al.addWidget(self.list, 1)
        al.addLayout(self.tune)
        # ---- in use
        self.used = QVBoxLayout()
        self.used.setSpacing(8)
        self.used.setContentsMargins(0, 0, 6, 0)
        inner = QWidget()
        iv = QVBoxLayout(inner)
        iv.setContentsMargins(0, 0, 0, 0)
        iv.addLayout(self.used)
        iv.addStretch(1)
        sc = QScrollArea()
        sc.setWidget(inner)
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sc.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        self.cards: dict[str, Card] = {}
        self.none = QLabel("Nothing is on.\n\nPick some under All, or a set.")
        self.none.setAlignment(Qt.AlignCenter)
        self.none.setProperty("dim", True)
        # ---- sets
        s = QWidget()
        sl = QVBoxLayout(s)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(8)
        self.sets = QListWidget()
        self.sets.setAccessibleName("Sets")
        self.sets.setFrameShape(QFrame.NoFrame)
        self.sets.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.sets.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        theme.styled(self.sets, lambda: "QListWidget { background: transparent; border: 0; outline: 0; } QListWidget::item { padding: 8px 10px; border-radius: 5px; }"
                                f"QListWidget::item:hover {{ background: {theme.HOVER}; }} QListWidget::item:selected {{ background: {theme.SELECT}; color: {theme.TEXT}; border: 0; }}")
        self.sets.setTextElideMode(Qt.ElideNone)
        self.sets.itemClicked.connect(self._use)
        self.sets.itemActivated.connect(self._use)
        self.sets.setContextMenuPolicy(Qt.CustomContextMenu)
        self.sets.customContextMenuRequested.connect(self._set_menu)
        self.save = QPushButton("Save what's on as a set…")
        self.save.clicked.connect(self.save_set)
        sl.addWidget(self.sets, 1)
        sl.addWidget(self.save)
        self.body = motion.pages(QStackedWidget(), 6)
        for w in (a, sc, s, self.none):
            self.body.addWidget(w)
        self.load = QLabel("")
        self.load.setProperty("dim", True)
        export = QPushButton("Export as you hear it…")
        export.setToolTip("Saves the song playing (or others you add) to a file with these enhancements on (Ctrl+Shift+X)")
        export.clicked.connect(self._export)
        foot = QHBoxLayout()
        foot.addWidget(self.load, 1)
        foot.addWidget(export)
        l = QVBoxLayout(self)
        l.setContentsMargins(14, 12, 12, 10)
        l.setSpacing(9)
        l.addLayout(top)
        l.addLayout(row)
        l.addLayout(tabs)
        l.addWidget(self.body, 1)
        l.addLayout(foot)
        self._key = ""
        self.tab = 0
        self._timer = QTimer(self, interval=500, timeout=self._load)
        self.fx.changed.connect(self.refresh)
        self.fx.tuned.connect(self._tuned)
        page.remasterChanged.connect(self._remastered)
        page.stemsChanged.connect(self._stems_changed)
        self.fill()
        self.show_tab(0)
        access.make_keyboard(self)

    def remaster_words(self) -> str:
        found, p = self.page.remaster_now()
        if self.player.now() is None:
            return "Mends what it finds in each song as it plays."
        x = self.fx.get(fx.REMASTER)
        if x is None or not x.on or not self.fx.on:
            return "Off."
        from .remaster import summary
        return summary(found, p)

    def stems_words(self, key: str) -> str:
        x = self.fx.get(key)
        if self.player.now() is not None and (x is None or not x.on or not self.fx.on):
            return "Off."
        return self.page.stems_now()

    def _stems_changed(self):
        for c in [getattr(self, "card", None)] + list(getattr(self, "cards", {}).values()):
            if c is not None and c.key in fx.STEM_KEYS:
                c.refresh_found()

    def _remastered(self):
        for c in [getattr(self, "card", None)] + list(getattr(self, "cards", {}).values()):
            if c is not None and c.key == fx.REMASTER:
                c.refresh()

    def _export(self):
        r = self.player.now()
        self.page.show_deliver([r.path] if r is not None else None)

    # ---- showing
    def on_open(self):
        self.refresh()
        self._timer.start()
        self._load()

    def hideEvent(self, e):
        if self._timer is not None:
            self._timer.stop()
            self.fx.set_bypass(False)
        super().hideEvent(e)

    def show_tab(self, i: int):
        self.tab = i
        self.tabs[i].setChecked(True)
        self.refresh()

    def fill(self):
        q, c = fold(self.search.text()).split(), self.cat.currentData()
        self.list.blockSignals(True)
        self.list.clear()
        last = ""
        for e in fx.ALL:
            if c == "*" and e.key not in self.fx.favourites or c not in ("", "*") and e.category != c:
                continue
            hay = fold(f"{e.name} {e.text} {e.category}")
            if not all(w in hay for w in q):
                continue
            if e.category != last:
                last = e.category
                if not c or c == "*":
                    h = QListWidgetItem(last.upper())
                    h.setFlags(Qt.NoItemFlags)
                    self.list.addItem(h)
            it = QListWidgetItem(e.name)
            it.setData(KEY, e.key)
            it.setData(Qt.AccessibleDescriptionRole, e.text)
            self.list.addItem(it)
            if e.key == self._key:
                self.list.setCurrentItem(it)
        self.list.blockSignals(False)
        self._names()

    def _names(self):
        for i in range(self.list.count()):
            it = self.list.item(i)
            k = it.data(KEY)
            if k:
                x = self.fx.get(k)
                it.setData(Qt.AccessibleTextRole, f"{fx.find(k).name}, {'on' if x is not None and x.on else 'off'}")

    def refresh(self):
        n = len([x for x in self.fx.items if x.on])
        self.info.setText(f"{n} on" if n and self.fx.on else f"{n}, all off" if n else "")
        for w, v in ((self.all_on, self.fx.on), (self.match, self.fx.match)):
            w.setChecked(v)
        self.match.setEnabled(not self.fx.leveled())
        self.without.setEnabled(bool(n) and self.fx.on)
        self.tabs[1].setText(f"In use ({len(self.fx.items)})" if self.fx.items else "In use")
        self.save.setEnabled(bool(self.fx.items))
        if not self.is_open and not self.isVisible():
            return
        self.list.viewport().update()
        self._names()
        if self.card is not None:
            self.card.refresh()
        if self.tab == 1:
            self._fill_used()
        elif self.tab == 2:
            self._fill_sets()
        self.body.setCurrentIndex(3 if self.tab == 1 and not self.fx.items else self.tab)

    def _tuned(self, key):
        for c in [self.card] + list(self.cards.values()):
            if c is not None and c.key == key:
                c.refresh()

    def _fill_used(self):
        want = [x.key for x in self.fx.items]
        if list(self.cards) != want:
            while self.used.count():
                w = self.used.takeAt(0).widget()
                if w is not None:
                    w.hide()
                    w.deleteLater()
            self.cards = {}
            for k in want:
                self.cards[k] = Card(self, k, True)
                self.used.addWidget(self.cards[k])
        for c in self.cards.values():
            c.refresh()

    def _fill_sets(self):
        now = self.fx.set_name()
        self.sets.clear()
        rows = [(n, [x.key for x in i], True) for n, i in sorted(self.fx.own.items())] + [(n, [x[0] for x in i], False) for n, i in fx.SETS]
        for n, keys, own in rows:
            it = QListWidgetItem(f"{n}\n{', '.join(fx.title_of(k).lower() for k in keys)}")
            it.setData(KEY, n)
            it.setData(KEY + 1, own)
            if own:
                it.setIcon(theme.glyph_icon("star_on"))
            self.sets.addItem(it)
            if n == now:
                self.sets.setCurrentItem(it)

    def _load(self):
        s = self.player.state
        if self.player.engine is None or not s.fx_n:
            self.load.setText("")
            return
        late = s.fx_lat / s.out_rate * 1000 if s.out_rate else 0
        bits = [f"{s.fx_load * 100:.1f} % of one processor core"]
        if late >= 1:
            bits.append(f"{late:.0f} ms late")
        if self.fx.match and not self.fx.leveled() and s.fx_gain > 0 and abs(20 * math.log10(s.fx_gain)) > .1:
            bits.append(f"level kept: {20 * math.log10(s.fx_gain):+.1f} dB")
        self.load.setText(", ".join(bits))

    # ---- doing
    def toggle_one(self, key: str):
        had = self.fx.get(key)
        if had is not None and had.on:
            self.fx.remove(key)
            access.announce(self, f"{fx.find(key).name} off")
        elif self.fx.add(key) is None:
            self.page.tell(f"No more than {fx.MOST} at once.")
        else:
            access.announce(self, f"{fx.find(key).name} on")
            if fx.find(key).file and not self.fx.get(key).file:
                QTimer.singleShot(0, lambda: self.choose_file(key))

    def star(self, key: str):
        self.fx.favourite(key, key not in self.fx.favourites)

    def choose(self, key: str):
        if key != self._key or self.card is None:
            self._key = key
            if self.card is not None:
                self.card.hide()
                self.card.deleteLater()
            self.card = Card(self, key, False)
            self.tune.addWidget(self.card)
        self.card.refresh()

    def choose_file(self, key: str):
        f, _ = QFileDialog.getOpenFileName(self.window(), "A recording of an impulse", "", "Sound (*.wav *.flac *.aif *.aiff *.wv *.ogg *.mp3)")
        if f:
            self.fx.set_file(key, f)
            self.player.load_impulses()

    def _use(self, it):
        n = it.data(KEY)
        if n != self.fx.set_name() or not self.fx.on:
            QTimer.singleShot(0, lambda: self.fx.use_set(n))

    def save_set(self):
        name, ok = QInputDialog.getText(self.window(), "Save as a set", "Name:", text="")
        if ok and name.strip():
            self.fx.save_set(name)
            self.page.tell(f"Saved as “{' '.join(name.split())[:60]}”")

    def _set_menu(self, at):
        it = self.sets.itemAt(at)
        if it is not None and it.data(KEY + 1):
            m = QMenu(self)
            m.addAction(f"Delete “{it.data(KEY)}”".replace("&", "&&"), lambda: self.fx.delete_set(it.data(KEY)))
            m.popup(self.sets.viewport().mapToGlobal(at))


def fill_menu(m: QMenu, page):
    """For the sound menu: the sets, and what's on."""
    f = page.player.fx
    m.addAction("All of them… (E)", page.toggle_fx)
    a = m.addAction("On")
    a.setCheckable(True)
    a.setChecked(f.on)
    a.triggered.connect(f.set_all)
    m.addAction("None", f.clear)
    m.addSeparator()
    now = f.set_name()
    for n in list(sorted(f.own)) + [n for n, _ in fx.SETS]:
        a = m.addAction(n.replace("&", "&&"))
        a.setCheckable(True)
        a.setChecked(n == now and f.on)
        a.triggered.connect(lambda _=False, n=n: f.use_set(n))


__all__ = ["FxPanel", "fill_menu", "count"]
