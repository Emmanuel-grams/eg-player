"""The sound equalizer: ten bands, presets, and its window. It works in the player and in movie mode, never in the editor
or in exports."""
from __future__ import annotations

import json
import math
import unicodedata

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QCheckBox, QDialog, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QPushButton,
                               QSlider, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from . import access, eqpresets, theme

BANDS = (31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
MOST = 12.0
FLAT = (0.0,) * len(BANDS)
PRESETS: dict[str, tuple[float, ...]] = {name: tuple(map(float, b)) for _g, name, b, _n, _k in eqpresets.PRESETS}
INFO: dict[str, tuple[str, str, str]] = {name: (group, note, kind) for group, name, _b, note, kind in eqpresets.PRESETS}
KINDS = {"standard": "Computed from a published curve.", "practice": "Set by mixing practice: adjust to taste.",
         "measured": "For this model only; yours may differ a little."}
_BY_BANDS = {b: name for name, b in reversed(PRESETS.items())}
_TAKEN = {name.casefold() for name in PRESETS}
OWN = "My setting"


def _clean(bands) -> tuple[float, ...] | None:
    try:
        out = tuple(max(-MOST, min(MOST, float(x))) for x in bands)
    except (TypeError, ValueError):
        return None
    return out if len(out) == len(BANDS) and all(x == x for x in out) else None


def response(bands, freqs, rate: float = 48000) -> list[float]:
    """What the bands add up to at these frequencies, in dB. The same arithmetic as FFmpeg's equalizer filter."""
    out = [0.0] * len(freqs)
    for f0, g in zip(BANDS, bands):
        if not g:
            continue
        w0 = 2 * math.pi * f0 / rate
        alpha = math.sin(w0) * math.sinh(math.log(2) / 2 * w0 / math.sin(w0))
        a = 10 ** (g / 40)
        b0, b1, b2, a0, a1, a2 = 1 + alpha * a, -2 * math.cos(w0), 1 - alpha * a, 1 + alpha / a, -2 * math.cos(w0), 1 - alpha / a
        for i, f in enumerate(freqs):
            w = 2 * math.pi * min(f, rate / 2) / rate
            z1, z2 = complex(math.cos(w), -math.sin(w)), complex(math.cos(2 * w), -math.sin(2 * w))
            out[i] += 20 * math.log10(max(1e-9, abs((b0 + b1 * z1 + b2 * z2) / (a0 + a1 * z1 + a2 * z2))))
    return out


_GRID = [20 * 1000 ** (i / 119) for i in range(120)]  # 20 Hz … 20 kHz


class Equalizer(QObject):
    changed = Signal()

    def __init__(self, qs, parent=None):
        super().__init__(parent)
        self.qs = qs
        self.load()

    def load(self):
        qs = self.qs
        self.on = bool(qs.value("eq/on", False, type=bool))
        self.headroom = bool(qs.value("eq/headroom", True, type=bool))
        self.bands = self._read(qs.value("eq/bands", "")) or FLAT
        self.own: dict[str, tuple[float, ...]] = {}
        self.unsaved: tuple[float, ...] | None = None  # what was set by hand before a preset took its place
        self._name = ""
        try:
            for name, bands in json.loads(qs.value("eq/own", "") or "{}").items():
                good = _clean(bands)
                if good and name:
                    self.own[self._free(str(name))] = good
        except (ValueError, TypeError, AttributeError, RecursionError):
            pass

    @staticmethod
    def _free(name: str) -> str:
        """The name, or a similar one if a preset that came with a newer version has it."""
        name = name[:40]
        return f"{name[:33]} (mine)" if name.casefold() in _TAKEN or name == OWN else name

    @staticmethod
    def _read(text) -> tuple[float, ...] | None:
        try:
            return _clean(json.loads(text))
        except (ValueError, TypeError, RecursionError):
            return None

    def _store(self):
        qs = self.qs
        qs.setValue("eq/on", self.on)
        qs.setValue("eq/headroom", self.headroom)
        qs.setValue("eq/bands", json.dumps(self.bands))
        qs.setValue("eq/own", json.dumps(self.own, ensure_ascii=False))
        self.changed.emit()

    def set_on(self, on: bool):
        if on != self.on:
            self.on = on
            self._store()

    def set_headroom(self, on: bool):
        if on != self.headroom:
            self.headroom = on
            self._store()

    def set_bands(self, bands):
        good = _clean(bands)
        if good and good != self.bands:
            self.bands = good
            self._store()

    def use(self, name: str, on: bool = True):
        now = self.name()
        bands = (self.unsaved if now else self.bands) if name == OWN else PRESETS.get(name) or self.own.get(name)
        if bands:
            if not now:
                self.unsaved = self.bands
            self.bands, self.on, self._name = bands, self.on or on, name
            self._store()

    def save_as(self, name: str) -> bool:
        name = " ".join(name.split())[:40]
        if not name or name.casefold() in _TAKEN or name.casefold() == OWN.casefold():
            return False
        self.own[name] = self.bands
        self._name, self.unsaved = name, None
        self._store()
        return True

    def remove(self, name: str):
        if self.own.pop(name, None) is not None:
            self._store()

    def name(self) -> str:
        """The preset that's set, or "" for something else."""
        if self._name and (self.own.get(self._name) or PRESETS.get(self._name)) == self.bands:
            return self._name
        return _BY_BANDS.get(self.bands) or next((n for n, b in self.own.items() if b == self.bands), "")

    @property
    def active(self) -> bool:
        return self.on and any(self.bands)

    # ---- for the player
    def preamp(self) -> float:
        """How far the sound is turned down first, so raised bands don't distort."""
        return -max(0.0, *response(self.bands, (*_GRID, *BANDS))) if self.headroom else 0.0

    def graph(self, rate: int = 48000) -> str:
        """The filters for FFmpeg. All bands are there, so they can be moved while the sound plays. Sound with a low
        sample rate is brought up to one that has them all: the filter refuses bands that can't be in the sound."""
        f = [f"aresample={rate if 44100 <= rate <= 384000 else 48000}", "aformat=sample_fmts=fltp",
             f"volume@pre=volume={self.preamp():.2f}dB:precision=float"]
        f += [f"equalizer@b{i}=f={hz}:t=o:w=1:g={g:.1f}" for i, (hz, g) in enumerate(zip(BANDS, self.bands))]
        f.append("alimiter=limit=0.97:attack=3:release=60:level=disabled")
        return ",".join(f)

    def live(self) -> list[tuple[str, str, str]]:
        """The same as commands to filters that are already running."""
        return [("volume", f"{self.preamp():.2f}dB", "volume@pre")] + [
            ("g", f"{g:.1f}", f"equalizer@b{i}") for i, g in enumerate(self.bands)]


# ------------------------------------------------------------------------------------------- the window
def _hz(f: int) -> str:
    return f"{f // 1000}k" if f >= 1000 else str(f)


def _spoken(f: int) -> str:
    return f"{f // 1000} kilohertz" if f >= 1000 else f"{f} hertz"


class _Curve(QWidget):
    """What the bands add up to."""

    def __init__(self, eq: Equalizer):
        super().__init__()
        self.eq = eq
        self.setMinimumHeight(96)
        self.setAccessibleName("Curve")

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QColor(theme.BORDER))
        p.setBrush(QColor("#0c0c0e"))
        p.drawRoundedRect(r, 6, 6)
        mid, span = r.center().y(), r.height() / 2 - 8
        p.setPen(QPen(QColor(theme.BORDER), 1, Qt.DotLine))
        p.drawLine(QPointF(r.left() + 6, mid), QPointF(r.right() - 6, mid))
        f = QFont("Segoe UI")
        f.setPixelSize(10)
        p.setFont(f)
        p.setPen(QColor(theme.TEXT_DIM))
        p.drawText(QRectF(r.left() + 8, r.top() + 2, 60, 14), Qt.AlignLeft | Qt.AlignVCenter, f"+{MOST:.0f} dB")
        p.drawText(QRectF(r.left() + 8, r.bottom() - 16, 60, 14), Qt.AlignLeft | Qt.AlignVCenter, f"−{MOST:.0f} dB")
        on = self.eq.active
        path = QPainterPath()
        for i, g in enumerate(response(self.eq.bands, _GRID)):
            pt = QPointF(r.left() + 8 + (r.width() - 16) * i / (len(_GRID) - 1), mid - span * max(-1.15, min(1.15, g / MOST)))
            path.lineTo(pt) if i else path.moveTo(pt)
        p.setClipRect(r)
        p.setPen(QPen(QColor(theme.ACCENT if on else theme.TEXT_DIM), 2))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        p.end()


def _plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))


NAME, HAY = Qt.UserRole, Qt.UserRole + 1


class EqualizerDialog(QDialog):
    def __init__(self, eq: Equalizer, parent=None):
        super().__init__(parent)
        self.eq = eq
        self.setWindowTitle("Equalizer")
        outer = QHBoxLayout(self)
        outer.setSpacing(14)
        # ---- the presets
        left = QVBoxLayout()
        left.setSpacing(6)
        self.search = QLineEdit()
        self.search.setPlaceholderText(f"Search {len(PRESETS)} presets")
        self.search.setAccessibleName("Search presets")
        self.search.setClearButtonEnabled(True)
        self.search.installEventFilter(self)
        self.tree = QTreeWidget()
        self.tree.setObjectName("eqTree")
        self.tree.setAccessibleName("Presets")
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(14)
        self.tree.setUniformRowHeights(True)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.setMinimumWidth(260)
        self.found = QLabel()
        self.found.setProperty("dim", True)
        left.addWidget(self.search)
        left.addWidget(self.tree, 1)
        left.addWidget(self.found)
        outer.addLayout(left, 2)
        # ---- the bands
        lay = QVBoxLayout()
        lay.setSpacing(10)
        outer.addLayout(lay, 3)
        row = QHBoxLayout()
        self.chk_on = QCheckBox("On")
        self.btn_save, self.btn_del = QPushButton("Save as…"), QPushButton("Delete")
        self.btn_flat = QPushButton("Flat")
        for b in (self.btn_save, self.btn_del, self.btn_flat):
            b.setAutoDefault(False)
        row.addWidget(self.chk_on)
        row.addStretch(1)
        row.addWidget(self.btn_save)
        row.addWidget(self.btn_del)
        row.addWidget(self.btn_flat)
        lay.addLayout(row)
        self.title, self.about = QLabel(), QLabel()
        self.title.setWordWrap(True)
        f = self.title.font()
        f.setBold(True)
        self.title.setFont(f)
        self.about.setWordWrap(True)
        self.about.setProperty("dim", True)
        self.about.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.about.setMinimumHeight(self.about.fontMetrics().lineSpacing() * 3 + 2)
        lay.addWidget(self.title)
        lay.addWidget(self.about)
        self.curve = _Curve(eq)
        lay.addWidget(self.curve, 1)
        grid = QGridLayout()
        grid.setHorizontalSpacing(4)
        self.sliders: list[QSlider] = []
        self.values: list[QLabel] = []
        for i, hz in enumerate(BANDS):
            s = QSlider(Qt.Vertical)
            s.setRange(int(-MOST * 10), int(MOST * 10))  # tenths of a decibel
            s.setSingleStep(5)
            s.setPageStep(20)
            s.setMinimumHeight(150)
            s.setAccessibleName(_spoken(hz))
            s.setToolTip("Double-click: 0 dB")
            s.installEventFilter(self)
            s.valueChanged.connect(self._moved)
            v, name = QLabel(), QLabel(_hz(hz))
            for lab in (v, name):
                lab.setAlignment(Qt.AlignCenter)
            v.setProperty("dim", True)
            grid.addWidget(v, 0, i)
            grid.addWidget(s, 1, i, Qt.AlignHCenter)
            grid.addWidget(name, 2, i)
            grid.setColumnMinimumWidth(i, 46)
            self.sliders.append(s)
            self.values.append(v)
        lay.addLayout(grid)
        self.chk_head = QCheckBox("Turn everything down as far as needed, so raised bands don't distort")
        lay.addWidget(self.chk_head)
        self.note = QLabel()
        self.note.setProperty("dim", True)
        self.note.setWordWrap(True)
        self.note.setMinimumHeight(self.note.fontMetrics().lineSpacing() * 2 + 2)
        self.note.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        lay.addWidget(self.note)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        close = QPushButton("Close")
        close.setDefault(True)
        close.clicked.connect(self.close)
        bottom.addWidget(close)
        lay.addLayout(bottom)
        self._items: dict[str, QTreeWidgetItem] = {}
        self._groups: list[QTreeWidgetItem] = []
        self._yours: list[str] | None = None
        self._mine = self._group("Yours")
        for name, (group, note, _kind) in INFO.items():
            if self._groups[-1].data(0, HAY) != group:
                self._group(group)
            self._items[name] = self._item(self._groups[-1], name, f"{name} {group} {note}", note)
        for g in self._groups[1:]:
            g.setText(0, f"{g.data(0, HAY)} ({g.childCount()})")
        self._send = QTimer(self, singleShot=True, interval=40, timeout=self._commit)
        self.search.textChanged.connect(self._filter)
        self.tree.currentItemChanged.connect(lambda it, _old: self._chosen(it))
        self.tree.itemClicked.connect(self._clicked)
        self.chk_on.toggled.connect(eq.set_on)
        self.chk_head.toggled.connect(eq.set_headroom)
        self.btn_save.clicked.connect(self._save)
        self.btn_del.clicked.connect(lambda: eq.remove(eq.name()))
        self.btn_flat.clicked.connect(lambda: eq.use("Flat", on=False))
        eq.changed.connect(self.refresh)
        self.passthrough = False
        access.make_keyboard(self)
        self.refresh()
        self._filter("")
        self.search.setFocus()

    # ---- the list
    def _group(self, name: str) -> QTreeWidgetItem:
        g = QTreeWidgetItem([name])
        g.setData(0, HAY, name)
        g.setFlags(Qt.ItemIsEnabled)
        f = g.font(0)
        f.setBold(True)
        g.setFont(0, f)
        self.tree.addTopLevelItem(g)
        self._groups.append(g)
        return g

    @staticmethod
    def _item(group: QTreeWidgetItem, name: str, hay: str, note: str) -> QTreeWidgetItem:
        it = QTreeWidgetItem([name])
        it.setData(0, NAME, name)
        it.setData(0, HAY, _plain(hay))
        it.setData(0, Qt.AccessibleDescriptionRole, note)
        it.setToolTip(0, note)
        group.addChild(it)
        return it

    def _filter(self, text: str):
        """Shows the presets that have every word in their name, group or description."""
        words = _plain(text).split()
        n = 0
        for g in self._groups:
            here = 0
            for i in range(g.childCount()):
                it = g.child(i)
                ok = all(w in it.data(0, HAY) for w in words)
                it.setHidden(not ok)
                here += ok
            g.setHidden(not here)
            if words:
                g.setExpanded(bool(here))
            n += here
        if not words:
            now = self.tree.currentItem()
            for g in self._groups:
                g.setExpanded(now is not None and now.parent() is g)
            if now is not None:
                self.tree.scrollToItem(now)
        self.found.setText("" if not words else "Nothing found" if not n else "1 preset" if n == 1 else f"{n} presets")

    def _first(self) -> QTreeWidgetItem | None:
        return next((g.child(i) for g in self._groups for i in range(g.childCount()) if not g.child(i).isHidden()), None)

    def _chosen(self, it):
        name = it.data(0, NAME) if it is not None else None
        if name and (name != (self.eq.name() or OWN) or not self.eq.on):
            self.eq.use(name)

    def _clicked(self, it, _column=0):
        if it.data(0, NAME):
            self._chosen(it)
        else:
            it.setExpanded(not it.isExpanded())

    def set_passthrough(self, on: bool):
        self.passthrough = on
        self.refresh()

    def refresh(self):
        eq = self.eq
        for c, on in ((self.chk_on, eq.on), (self.chk_head, eq.headroom)):
            c.blockSignals(True)
            c.setChecked(on)
            c.blockSignals(False)
        for s, v, g in zip(self.sliders, self.values, eq.bands):
            if not s.isSliderDown():
                s.blockSignals(True)
                s.setValue(round(g * 10))
                s.blockSignals(False)
            v.setText(f"{g:+.1f}" if g else "0")
        now = eq.name()
        self.tree.blockSignals(True)
        yours = ([OWN] if not now or eq.unsaved else []) + sorted(eq.own, key=str.casefold)
        if yours != self._yours:
            self._yours = yours
            self._mine.takeChildren()
            for n in yours:
                self._item(self._mine, n, f"{n} yours", "Not saved yet." if n == OWN else "Your own setting.")
            self._mine.setText(0, f"Yours ({len(yours)})")
            self._mine.setHidden(not yours)
            if self.search.text():
                self._filter(self.search.text())
        mine = [self._mine.child(i) for i in range(self._mine.childCount())]
        it = next((x for x in mine if x.data(0, NAME) == (now or OWN)), None) or self._items.get(now)
        if it is not self.tree.currentItem():
            self.tree.setCurrentItem(it)
        self.tree.blockSignals(False)
        self.tree.viewport().update()
        group, note, kind = INFO.get(now, ("Yours", "Your own setting." if now else "Set by hand. “Save as…” keeps it under a name.", ""))
        self.title.setText(now or OWN)
        self.about.setText(" ".join(x for x in (f"{group}.", note, KINDS.get(kind, "")) if x))
        self.btn_del.setEnabled(now in eq.own)
        self.btn_save.setEnabled(not now)
        self.note.setText("The sound goes to your receiver untouched (Enhancements, Sound), so the equalizer has no effect now."
                          if self.passthrough else "For every video in the player and in movie mode, but not in the editor or in exports.")
        self.curve.update()

    def _moved(self):
        for s, v in zip(self.sliders, self.values):
            v.setText(f"{s.value() / 10:+.1f}" if s.value() else "0")
        self._send.start()

    def _commit(self):
        if not self.eq.on:
            self.eq.on = True  # moving a band without hearing anything would be odd
        self.eq.set_bands([s.value() / 10 for s in self.sliders])

    def _save(self):
        name, ok = QInputDialog.getText(self, "Save the setting", "Name:")
        if ok and not self.eq.save_as(name):
            self.note.setText("Please choose another name.")

    def showEvent(self, e):
        super().showEvent(e)
        self.tree.doItemsLayout()  # the rows' height is known only now
        if self.tree.currentItem() is not None:
            self.tree.scrollToItem(self.tree.currentItem(), QTreeWidget.PositionAtCenter)

    def eventFilter(self, o, e):
        if e.type() == e.Type.MouseButtonDblClick and o in self.sliders:
            o.setValue(0)
            return True
        if o is self.search and e.type() == e.Type.KeyPress:
            if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Down):  # not the window's Close
                it = self._first() if self.search.text().strip() else self.tree.currentItem()
                if it is not None:
                    self.tree.setFocus(Qt.ShortcutFocusReason)
                    self.tree.setCurrentItem(it)
                return True
            if e.key() == Qt.Key_Escape and self.search.text():
                self.search.clear()
                return True
        return super().eventFilter(o, e)
