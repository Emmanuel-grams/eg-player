"""Comparing versions and taking notes: up to four versions (A to D) in memory, heard one at a time and switched in an instant,
matched in loudness and lined up; a waveform down to single samples, loops with exact edges, markers and notes at a moment or about a
stretch, as a list to copy, save or print; and a blind test (ABX) whose result is a number. The engine does the playing (shell/egcmp.h)."""
from __future__ import annotations

import csv
import io
import math
import os
import random
import subprocess
import threading
from array import array
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem,
                               QMenu, QMessageBox, QPushButton, QSplitter, QToolButton, QVBoxLayout, QWidget)

from .. import access, paths, theme
from . import engine as eng
from .ui import font

LETTERS = "ABCD"
HEAD = 12.0                 # seconds of each kept, for lining them up
MOST = 1 << 30              # bytes of decoded music in all (a gigabyte), so a PC isn't brought to its knees
COLOURS = (QColor("#5a9cff"), QColor("#ffb547"), QColor("#4cd17a"), QColor("#ff6fa8"))


def clock(t: float, ms: bool = True) -> str:
    t = max(0.0, t)
    m, s = divmod(t, 60)
    h, m = divmod(int(m), 60)
    text = f"{m}:{s:06.3f}" if ms else f"{m}:{int(s):02d}"
    return f"{h}:{text.zfill(9 if ms else 5)}" if h else text


@dataclass
class Version:
    path: str
    name: str
    frames: int
    lufs: float
    peak: float
    head: array = field(repr=False)
    gain: float = 0.0           # dB, as heard
    offset: int = 0             # frames: where it's read against the shared place


def native_rate(path: str) -> int:
    try:
        out = subprocess.run([str(paths.bin_dir() / "ffprobe.exe"), "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate",
                              "-of", "csv=p=0", path], capture_output=True, text=True, timeout=20, creationflags=0x08000000).stdout
        return int(out.strip().splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return 48000


def decode(path: str, rate: int) -> array:
    """The whole file as floats, left and right by turns."""
    p = subprocess.run([str(paths.bin_dir() / "ffmpeg.exe"), "-v", "error", "-nostdin", "-i", path, "-map", "a:0", "-ac", "2", "-ar", str(rate),
                        "-f", "f32le", "-"], capture_output=True, timeout=900, creationflags=0x08000000)
    raw = p.stdout[: len(p.stdout) // 8 * 8]
    if not raw:
        raise ValueError((p.stderr or b"").decode("utf-8", "replace").strip().splitlines()[-1:] or "nothing in it")
    out = array("f")
    out.frombytes(raw)
    return out


class Wave(QWidget):
    """The chosen version's waveform: wheel zooms, a drag chooses a stretch, a click goes there. Close up, single samples."""
    sought = Signal(int)
    chose = Signal(int, int)

    def __init__(self, w: CompareWindow):
        super().__init__()
        self.w = w
        self.setMinimumHeight(220)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Waveform")
        self.a, self.b = 0, 1
        self.sel: tuple[int, int] | None = None
        self._press: QPointF | None = None
        self._drag = False
        self._cache: tuple | None = None
        self._mouse: QPointF | None = None

    def total(self) -> int:
        return max(1, max((v.frames for v in self.w.versions if v), default=1))

    def whole(self):
        self.a, self.b = 0, self.total()
        self.update()

    def zoom(self, k: float, around: float | None = None):
        n = self.b - self.a
        c = self.a + n * (around if around is not None else .5)
        m = max(24, min(self.total(), int(n * k)))
        a = int(c - m * (around if around is not None else .5))
        a = max(0, min(a, max(0, self.total() - m)))
        self.a, self.b = a, a + m
        self.update()

    def show_range(self, a: int, b: int):
        pad = max(24, (b - a) // 20)
        self.a, self.b = max(0, a - pad), min(self.total(), b + pad)
        self.update()

    def follow(self, frame: int):
        """Keeps the playhead in sight while playing."""
        if not self._drag and not (self.a <= frame <= self.b) and self.b - self.a < self.total():
            n = self.b - self.a
            self.a = max(0, min(frame - n // 10, self.total() - n))
            self.b = self.a + n

    def x_of(self, f: float) -> float:
        return (f - self.a) / max(1, self.b - self.a) * self.width()

    def f_of(self, x: float) -> int:
        return int(self.a + x / max(1, self.width()) * (self.b - self.a))

    def paintEvent(self, _e):
        W = self.w
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor("#0d0d10"))
        rate = W.rate or 48000
        top = 18
        # the ruler
        span = (self.b - self.a) / rate
        step = next((s for s in (0.0005, 0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300) if span / s <= max(4, w / 110)), 600)
        p.setFont(font(9, mono=True))
        t = math.ceil(self.a / rate / step) * step
        while t * rate <= self.b:
            x = self.x_of(t * rate)
            p.setPen(QColor(255, 255, 255, 30))
            p.drawLine(QPointF(x, top), QPointF(x, h))
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(QRectF(x + 3, 2, 110, 14), Qt.AlignLeft, clock(t) if step < 1 else clock(t, False))
            t += step
        # marks and the loop under the music
        if W.loop and W.sel_loop:
            a, b = W.sel_loop
            p.fillRect(QRectF(self.x_of(a), top, self.x_of(b) - self.x_of(a), h - top), QColor(255, 181, 71, 36))
        if self.sel:
            a, b = self.sel
            p.fillRect(QRectF(self.x_of(a), top, self.x_of(b) - self.x_of(a), h - top), QColor(90, 156, 255, 46))
        for nid, at, till, text in W.notes:
            x = self.x_of(at * rate)
            if till is not None:
                p.fillRect(QRectF(x, top, self.x_of(till * rate) - x, 6), QColor(255, 111, 168, 140))
            p.setPen(QPen(QColor(255, 111, 168, 200), 1))
            p.drawLine(QPointF(x, top), QPointF(x, h))
        # the music
        v = W.current()
        mid_l, mid_r, half = top + (h - top) * .25, top + (h - top) * .75, (h - top) * .23
        col = COLOURS[W.sel]
        if W.blind is not None:     # what it looks like would give X away
            p.setPen(QColor(theme.TEXT_DIM))
            p.setFont(font(12))
            p.drawText(QRectF(0, top, w, h - top), Qt.AlignCenter, "Hidden during the blind test")
            v = None
        if v is not None and W.engine is not None:
            per = (self.b - self.a) / max(1, w)
            if per > 2:
                key = (W.sel, self.a, self.b, w, v.offset, v.frames)
                if self._cache is None or self._cache[0] != key:
                    self._cache = (key, W.engine.cmp_peaks(W.sel, self.a, self.b, w))
                pk = self._cache[1]
                p.setPen(QPen(col, 1))
                for x in range(min(w, len(pk) // 4)):
                    l0, l1, r0, r1 = pk[x * 4: x * 4 + 4]
                    p.drawLine(QPointF(x + .5, mid_l - l1 * half), QPointF(x + .5, mid_l - l0 * half))
                    p.drawLine(QPointF(x + .5, mid_r - r1 * half), QPointF(x + .5, mid_r - r0 * half))
            else:
                n = self.b - self.a + 2
                fr = W.engine.cmp_frames(W.sel, self.a, n)
                for side, mid in ((0, mid_l), (1, mid_r)):
                    path = QPainterPath()
                    for k in range(n):
                        pt = QPointF(self.x_of(self.a + k), mid - fr[k * 2 + side] * half)
                        path.lineTo(pt) if k else path.moveTo(pt)
                    p.setPen(QPen(col, 1.3))
                    p.drawPath(path)
                    if per < .25:
                        p.setBrush(col)
                        for k in range(n):
                            p.drawEllipse(QPointF(self.x_of(self.a + k), mid - fr[k * 2 + side] * half), 2.4, 2.4)
                        p.setBrush(Qt.NoBrush)
        p.setPen(QColor(255, 255, 255, 40))
        p.drawLine(QPointF(0, mid_l), QPointF(w, mid_l))
        p.drawLine(QPointF(0, mid_r), QPointF(w, mid_r))
        p.setPen(QColor(theme.TEXT_DIM))
        p.drawText(QRectF(4, mid_l - half, 20, 14), Qt.AlignLeft, "L")
        p.drawText(QRectF(4, mid_r - half, 20, 14), Qt.AlignLeft, "R")
        # where it plays
        x = self.x_of(W.frame)
        p.setPen(QPen(QColor("#ffffff"), 1.5))
        p.drawLine(QPointF(x, top), QPointF(x, h))
        if self._mouse is not None:
            f = self.f_of(self._mouse.x())
            W.readout.setText(f"{clock(f / rate)}   ·   sample {f:,}")
        p.end()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press, self._drag = e.position(), False

    def mouseMoveEvent(self, e):
        self._mouse = e.position()
        if self._press is not None and abs(e.position().x() - self._press.x()) > 4:
            self._drag = True
            a, b = sorted((self.f_of(self._press.x()), self.f_of(e.position().x())))
            self.sel = (max(0, a), min(self.total(), b))
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton or self._press is None:
            return
        if self._drag and self.sel:
            self.chose.emit(*self.sel)
        else:
            self.sel = None
            self.sought.emit(max(0, self.f_of(e.position().x())))
        self._press, self._drag = None, False
        self.update()

    def mouseDoubleClickEvent(self, e):
        self.show_range(*self.sel) if self.sel else self.whole()

    def leaveEvent(self, e):
        self._mouse = None
        self.w.readout.setText("")
        self.update()

    def wheelEvent(self, e):
        d = e.angleDelta().y() or e.angleDelta().x()
        if e.modifiers() & Qt.ShiftModifier:
            n = self.b - self.a
            shift = int(-n * .1 * (1 if d > 0 else -1))
            self.a = max(0, min(self.a + shift, self.total() - n))
            self.b = self.a + n
            self.update()
        else:
            self.zoom(1 / 1.25 if d > 0 else 1.25, e.position().x() / max(1, self.width()))

    def keyPressEvent(self, e):
        k = e.key()
        if k in (Qt.Key_Plus, Qt.Key_Equal):
            self.zoom(1 / 1.5)
        elif k == Qt.Key_Minus:
            self.zoom(1.5)
        elif k == Qt.Key_Home:
            self.sought.emit(0)
        else:
            super().keyPressEvent(e)


class Card(QFrame):
    """One version: its letter, its name, its loudness and what's done to it."""
    clicked = Signal(int)

    def __init__(self, slot: int, w: CompareWindow):
        super().__init__()
        self.slot, self.w = slot, w
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(74)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName(f"Version {LETTERS[slot]}")

    def paintEvent(self, _e):
        W, v = self.w, self.w.versions[self.slot]
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        hidden = W.blind is not None
        heard = getattr(W, "_blind_heard", 2)
        on = (heard == 0 and self.slot == W.blind.a or heard == 1 and self.slot == W.blind.b) if hidden else W.sel == self.slot and v is not None
        col = COLOURS[self.slot]
        p.setPen(QPen(col if on else QColor(theme.BORDER), 2 if on else 1))
        p.setBrush(QColor(col.red(), col.green(), col.blue(), 40) if on else QColor(theme.PANEL))
        p.drawRoundedRect(r, 6, 6)
        p.setPen(col)
        p.setFont(font(26, QFont.DemiBold))
        letter = LETTERS[self.slot] if not hidden else ("A", "B", "X", "")[W.blind.card_of(self.slot)]
        p.drawText(QRectF(10, 0, 40, r.height()), Qt.AlignVCenter | Qt.AlignLeft, letter)
        p.setFont(font(11.5, QFont.DemiBold))
        p.setPen(QColor(theme.TEXT))
        x = 52
        if hidden:
            if self.slot in (W.blind.a, W.blind.b):
                p.drawText(QRectF(x, 10, r.width() - x - 8, 18), Qt.AlignLeft, "Blind test: names hidden")
        elif v is None:
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(QRectF(x, 0, r.width() - x - 8, r.height()), Qt.AlignVCenter | Qt.AlignLeft,
                       "Loading…" if W.loading.get(self.slot) else "Empty: click to choose a file")
        else:
            fm = p.fontMetrics()
            p.drawText(QRectF(x, 10, r.width() - x - 8, 18), Qt.AlignLeft, fm.elidedText(v.name, Qt.ElideMiddle, int(r.width() - x - 8)))
            p.setFont(font(10, mono=True))
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(QRectF(x, 30, r.width() - x - 8, 16), Qt.AlignLeft, f"{v.lufs:.1f} LUFS · peak {v.peak:+.1f} dBTP · {clock(v.frames / W.rate, False)}")
            p.drawText(QRectF(x, 47, r.width() - x - 8, 16), Qt.AlignLeft,
                       f"heard {v.gain:+.1f} dB" + (f" · {v.offset / W.rate * 1000:+.2f} ms later" if v.offset else ""))
            self.setToolTip(f"{v.path}\nRead {v.offset:+d} samples against A" if v.offset else v.path)
        p.end()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit(self.slot)
        elif e.button() == Qt.RightButton and self.w.blind is None:
            m = QMenu(self)
            m.addAction("Another file…", lambda: self.w.choose(self.slot))
            a = m.addAction("Empty this one", lambda: self.w.remove(self.slot))
            a.setEnabled(self.w.versions[self.slot] is not None)
            m.exec(e.globalPosition().toPoint())

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.clicked.emit(self.slot)
        else:
            super().keyPressEvent(e)


class Blind:
    """ABX: X is A or B, by chance each time; you say which. The result is how likely that many right answers are by guessing."""

    def __init__(self, a: int, b: int, trials: int):
        self.a, self.b, self.trials = a, b, trials
        self.right = 0
        self.done = 0
        self.x = random.choice((a, b))

    def card_of(self, slot: int) -> int:
        return 0 if slot == self.a else 1 if slot == self.b else 3

    def answer(self, says_a: bool) -> bool:
        good = (self.x == self.a) == says_a
        self.right += good
        self.done += 1
        self.x = random.choice((self.a, self.b))
        return good

    @property
    def over(self) -> bool:
        return self.done >= self.trials

    def chance(self) -> float:
        """The chance of at least this many right answers by guessing."""
        n, k = self.done, self.right
        return sum(math.comb(n, i) for i in range(k, n + 1)) / 2 ** n if n else 1.0


class CompareWindow(QWidget):
    _loaded = Signal(int, object, str)

    def __init__(self, page):
        super().__init__(None, Qt.Window)
        self.page, self.player, self.lib = page, page.player, page.lib
        self.setWindowTitle(f"Compare and take notes — {paths.APP_NAME}")
        self.resize(1180, 720)
        self.versions: list[Version | None] = [None] * 4
        self.loading: dict[int, bool] = {}
        self.engine: eng.Engine | None = None
        self.rate = 0
        self.sel = 0
        self.frame = 0
        self.playing = False
        self.match = True
        self.own = False
        self.loop = False
        self.sel_loop: tuple[int, int] | None = None
        self.notes: list = []
        self.blind: Blind | None = None
        self.quitting = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 8)
        lay.setSpacing(8)
        cards = QHBoxLayout()
        cards.setSpacing(8)
        self.cards = [Card(i, self) for i in range(4)]
        for c in self.cards:
            c.clicked.connect(self._card)
            cards.addWidget(c, 1)
        lay.addLayout(cards)
        opts = QHBoxLayout()
        opts.setSpacing(6)
        self.place = QComboBox()
        self.place.setAccessibleName("Where a switch goes")
        self.place.addItem("Switch at the same place", False)
        self.place.addItem("Each keeps its own place", True)
        self.place.activated.connect(lambda i: self.set_own(self.place.itemData(i)))
        self.chk_match = QCheckBox("Same loudness")
        self.chk_match.setToolTip("Each is turned down to the quietest one's integrated loudness (EBU R 128), so louder can't sound better")
        self.chk_match.setChecked(True)
        self.chk_match.toggled.connect(self.set_match)
        self.btn_align = QPushButton("Line up with A")
        self.btn_align.setToolTip("Finds where each one's music begins against A's, to the sample")
        self.btn_align.clicked.connect(self.align)
        self.btn_earlier, self.btn_later = QToolButton(), QToolButton()
        self.btn_earlier.setText("◀ 1 ms")
        self.btn_later.setText("1 ms ▶")
        for b, d in ((self.btn_earlier, -1), (self.btn_later, 1)):
            b.setToolTip("Moves the chosen version against the others (Shift: one sample)")
            b.clicked.connect(lambda _=False, d=d: self.nudge(d))
        self.btn_blind = QPushButton("Blind test (ABX)…")
        self.btn_blind.clicked.connect(self.start_blind)
        for x in (self.place, self.chk_match, self.btn_align, self.btn_earlier, self.btn_later):
            opts.addWidget(x)
        opts.addStretch(1)
        opts.addWidget(self.btn_blind)
        lay.addLayout(opts)
        self.blind_bar = QWidget()
        bl = QHBoxLayout(self.blind_bar)
        bl.setContentsMargins(0, 0, 0, 0)
        self.blind_text = QLabel("")
        self.blind_text.setFont(font(12, QFont.DemiBold))
        self.hear = [QPushButton(f"Hear {k} ({k})") for k in "ABX"]
        for i, b in enumerate(self.hear):
            b.clicked.connect(lambda _=False, i=i: self._blind_hear(i))
        self.btn_is_a, self.btn_is_b, self.btn_stop_blind = QPushButton("X is A"), QPushButton("X is B"), QPushButton("Stop the test")
        self.btn_is_a.setProperty("accent", True)
        self.btn_is_b.setProperty("accent", True)
        self.btn_is_a.clicked.connect(lambda: self.answer(True))
        self.btn_is_b.clicked.connect(lambda: self.answer(False))
        self.btn_stop_blind.clicked.connect(self.stop_blind)
        bl.addWidget(self.blind_text, 1)
        for b in (*self.hear, self.btn_is_a, self.btn_is_b, self.btn_stop_blind):
            bl.addWidget(b)
        self.blind_bar.hide()
        lay.addWidget(self.blind_bar)
        split = QSplitter(Qt.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self.wave = Wave(self)
        self.wave.sought.connect(self.seek)
        self.wave.chose.connect(self._chosen)
        ll.addWidget(self.wave, 1)
        tr = QHBoxLayout()
        self.btn_play = QPushButton("Play")
        self.btn_play.setProperty("accent", True)
        self.btn_play.clicked.connect(self.toggle)
        self.position = QLabel("–")
        self.position.setFont(font(12, mono=True))
        self.chk_loop = QCheckBox("Loop the chosen stretch")
        self.chk_loop.setEnabled(False)
        self.chk_loop.toggled.connect(self.set_loop)
        tr.addWidget(self.btn_play)
        tr.addWidget(self.position)
        tr.addSpacing(10)
        tr.addWidget(self.chk_loop)
        tr.addStretch(1)
        for text, slot in (("Whole", lambda: self.wave.whole()), ("The stretch", lambda: self.wave.show_range(*self.wave.sel) if self.wave.sel else None),
                           ("+", lambda: self.wave.zoom(1 / 1.5)), ("−", lambda: self.wave.zoom(1.5))):
            b = QToolButton()
            b.setText(text)
            b.setAccessibleName({"+": "Closer", "−": "Farther"}.get(text, text))
            b.clicked.connect(slot)
            tr.addWidget(b)
        ll.addLayout(tr)
        self.readout = QLabel("")
        self.readout.setProperty("dim", True)
        self.readout.setFont(font(10, mono=True))
        ll.addWidget(self.readout)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        t = QLabel("Notes")
        t.setFont(font(12, QFont.DemiBold))
        self.btn_export = QToolButton()
        self.btn_export.setText("Copy, save, print")
        self.btn_export.setPopupMode(QToolButton.InstantPopup)
        m = QMenu(self.btn_export)
        m.addAction("Copy them as text", self.copy_notes)
        m.addAction("Save as text…", lambda: self.save_notes("txt"))
        m.addAction("Save as CSV, for a spreadsheet…", lambda: self.save_notes("csv"))
        m.addAction("Print…", self.print_notes)
        self.btn_export.setMenu(m)
        head.addWidget(t)
        head.addStretch(1)
        head.addWidget(self.btn_export)
        rl.addLayout(head)
        self.list = QListWidget()
        self.list.setAccessibleName("Notes")
        self.list.itemDoubleClicked.connect(self._go_note)
        rl.addWidget(self.list, 1)
        nb = QHBoxLayout()
        for text, slot, tip in (("Note (N)", self.add_note, "A note at the playhead"), ("About the stretch (R)", self.add_region, "A note about the chosen stretch"),
                                ("Change", self.edit_note, "Its text (F2)"), ("Delete", self.drop_note, "Delete")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setAutoDefault(False)
            b.clicked.connect(slot)
            nb.addWidget(b)
        rl.addLayout(nb)
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([820, 340])
        lay.addWidget(split, 1)
        self.status = QLabel("Choose up to four versions: click a card, or right-click songs in the library and choose Compare.")
        self.status.setProperty("dim", True)
        lay.addWidget(self.status)
        for keys, slot in ((("1",), lambda: self._card(0)), (("2",), lambda: self._card(1)), (("3",), lambda: self._card(2)), (("4",), lambda: self._card(3)),
                           (("Space",), self.toggle), (("N",), self.add_note), (("R",), self.add_region), (("F2",), self.edit_note),
                           (("Delete",), self.drop_note), (("L",), lambda: self.chk_loop.setChecked(not self.chk_loop.isChecked())),
                           (("Shift+Left",), lambda: self.nudge(-1, True)), (("Shift+Right",), lambda: self.nudge(1, True)),
                           (("A",), lambda: self._blind_hear(0)), (("B",), lambda: self._blind_hear(1)), (("X",), lambda: self._blind_hear(2))):
            for k in keys:
                sc = QShortcut(QKeySequence(k), self, slot)
                sc.setContext(Qt.WindowShortcut)
        self._loaded.connect(self._on_loaded)
        self._timer = QTimer(self, interval=33, timeout=self._step)
        access.make_keyboard(self)

    # ---------------------------------------------------------------- versions
    def current(self) -> Version | None:
        return self.versions[self.sel]

    def _need(self) -> bool:
        if self.engine is None:
            if not self.player._need():
                return False
            self.engine = self.player.engine
        return True

    def open(self, files: list[str]):
        free = [i for i in range(4) if self.versions[i] is None and not self.loading.get(i)]
        for slot, f in zip(free, files):
            self.load(slot, f)

    def choose(self, slot: int):
        path, _ = QFileDialog.getOpenFileName(self, f"Version {LETTERS[slot]}", os.path.dirname(self.current().path) if self.current() else os.path.expanduser("~"),
                                              "Sound (" + " ".join("*." + x for x in sorted(paths.MUSIC_EXTS)) + ");;Everything (*)")
        if path:
            self.load(slot, path)

    def load(self, slot: int, path: str):
        if not self._need():
            return
        if not self.rate:          # the first one: comparing begins, at a rate the device plays as it is
            if self.player.playing:
                self.player.stop()
            self.rate = self.engine.cmp_rate(native_rate(path))
            self.engine.cmp_begin(self.rate)
            self.player.leave_compare = self.leave
        self.loading[slot] = True
        self.cards[slot].update()
        self.status.setText(f"Reading {os.path.basename(path)}…")
        threading.Thread(target=self._read, args=(slot, path, self.rate), daemon=True).start()

    def _read(self, slot: int, path: str, rate: int):
        try:
            frames = decode(path, rate)
            used = sum(v.frames * 8 for v in self.versions if v) + len(frames) * 4
            if used > MOST:
                raise ValueError("together they would take more than a gigabyte of memory; choose shorter or fewer ones")
            m = eng.FileMeter(rate)
            m.feed(frames)
            o = m.read()
            m.close()
            v = Version(path, self._name(path), len(frames) // 2, o.i if o.i > -150 else -70.0, max(o.tp_max[0], o.tp_max[1]), frames[: int(HEAD * rate) * 2])
            self._loaded.emit(slot, (v, frames), "")
        except Exception as e:
            self._loaded.emit(slot, None, str(e) or "it can't be read")

    def _name(self, path: str) -> str:
        r = self.lib.db.execute("SELECT title, artist FROM songs WHERE path=? LIMIT 1", (path,)).fetchone()
        if r and r[0]:
            return f"{r[0]} — {r[1]}" if r[1] else r[0]
        return os.path.basename(path)

    def _on_loaded(self, slot: int, got, error: str):
        self.loading.pop(slot, None)
        if got is None or self.engine is None or not self.rate:
            self.status.setText(f"Version {LETTERS[slot]} couldn't be read: {error}")
            self.cards[slot].update()
            return
        v, frames = got
        self.engine.cmp_load(slot, frames, 1.0)
        self.versions[slot] = v
        del frames
        self._gains()
        if sum(1 for x in self.versions if x) == 1:
            self.select(slot)
            self.wave.whole()
        self.status.setText(f"{LETTERS[slot]}: {v.name}. Keys 1 to 4 switch, Space plays, N writes a note.")
        self._notes()
        self.cards[slot].update()
        self.wave.update()

    def remove(self, slot: int):
        if self.versions[slot] is None or self.engine is None:
            return
        self.versions[slot] = None
        self.engine.cmp_load(slot, array("f"), 1.0)
        if self.sel == slot:
            other = next((i for i, v in enumerate(self.versions) if v), 0)
            self.select(other)
        self._gains()
        self.cards[slot].update()

    def _gains(self):
        """The same loudness: each turned down to the quietest one's."""
        have = [v for v in self.versions if v]
        low = min((v.lufs for v in have), default=0.0)
        for i, v in enumerate(self.versions):
            if v is None:
                continue
            v.gain = (low - v.lufs) if self.match else 0.0
            self.engine.cmp_set(eng.CMP_GAIN, i, 10 ** (v.gain / 20))
        for c in self.cards:
            c.update()

    def set_match(self, on: bool):
        if self.blind is not None and not on:
            self.chk_match.setChecked(True)
            return
        self.match = on
        if self.engine is not None:
            self._gains()

    def set_own(self, on: bool):
        self.own = on
        if self.engine is not None:
            self.engine.cmp_set(eng.CMP_OWN, 0, 1 if on else 0)

    def align(self):
        a = self.versions[0]
        if a is None or self.engine is None:
            self.status.setText("A is needed to line the others up with.")
            return
        said = []
        for i, v in enumerate(self.versions[1:], 1):
            if v is None:
                continue
            v.offset = eng.align(a.head, v.head, self.rate)
            self.engine.cmp_set(eng.CMP_OFFSET, i, v.offset)
            said.append(f"{LETTERS[i]} {v.offset / self.rate * 1000:+.2f} ms")
        self.status.setText("Lined up: " + ", ".join(said) if said else "Nothing to line up with A yet.")
        for c in self.cards:
            c.update()

    def nudge(self, d: int, sample: bool = False):
        v = self.current()
        if v is None or self.sel == 0 or self.engine is None:
            return
        if QGuiApplication.keyboardModifiers() & Qt.ShiftModifier:
            sample = True
        v.offset += d * (1 if sample else max(1, self.rate // 1000))
        self.engine.cmp_set(eng.CMP_OFFSET, self.sel, v.offset)
        self.cards[self.sel].update()
        self.wave.update()

    # ---------------------------------------------------------------- hearing
    def select(self, slot: int):
        if self.versions[slot] is None or self.engine is None:
            return
        self.sel = slot
        self.engine.cmp_select(slot)
        self._notes()
        for c in self.cards:
            c.update()
        self.wave.update()

    def _card(self, slot: int):
        if self.blind is not None:
            return
        if self.versions[slot] is None and not self.loading.get(slot):
            self.choose(slot)
        else:
            self.select(slot)

    def toggle(self):
        if self.engine is None or not any(self.versions):
            return
        self.engine.cmp_set(eng.CMP_PLAY, value=0 if self.playing else 1)

    def seek(self, frame: int):
        if self.engine is not None:
            self.engine.cmp_seek(frame)
            self.frame = frame
            self.wave.update()

    def _chosen(self, a: int, b: int):
        self.chk_loop.setEnabled(b - a > 32)
        self.sel_loop = (a, b)
        if self.loop:
            self._apply_loop()

    def set_loop(self, on: bool):
        self.loop = on and self.sel_loop is not None
        self._apply_loop()
        if self.loop:
            self.seek(self.sel_loop[0])
        self.wave.update()

    def _apply_loop(self):
        if self.engine is None:
            return
        a, b = self.sel_loop or (0, 0)
        self.engine.cmp_set(eng.CMP_LOOP, 0, 1 if self.loop else 0, a, b)

    def showEvent(self, e):
        super().showEvent(e)
        self._timer.start()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def _step(self):
        if self.engine is None or not self.rate:
            return
        st = self.engine.cmp_state()
        if not st.active:
            return
        self.playing = bool(st.playing)
        self.frame = st.frame
        if self.playing:
            self.wave.follow(self.frame)
        v = self.current()
        total = v.frames if v else 0
        self.position.setText(f"{clock(self.frame / self.rate)} / {clock(total / self.rate)}   ·   sample {self.frame:,}")
        self.btn_play.setText("Pause" if self.playing else "Play")
        self.wave.update()

    def leave(self):
        """Back to the music as usual: the versions go."""
        if self.engine is not None and self.rate:
            self.engine.cmp_end()
        self.rate = 0
        self.versions = [None] * 4
        self.loading.clear()
        self.blind = None
        self.blind_bar.hide()
        self.player.leave_compare = None
        for c in self.cards:
            c.update()
        self.notes = []
        self.list.clear()
        if self.isVisible() and not self.quitting:
            self.hide()

    def closeEvent(self, e):
        self.leave()
        e.accept()

    # ---------------------------------------------------------------- notes
    def _notes(self):
        v = self.current()
        self.notes = self.lib.notes(v.path) if v else []
        self.list.clear()
        for nid, at, till, text in self.notes:
            when = clock(at) + (f"–{clock(till)}" if till is not None else "")
            it = QListWidgetItem(f"{when}   {text}" if text else when)
            it.setData(Qt.UserRole, (nid, at, till, text))
            self.list.addItem(it)
        self.wave.update()

    def add_note(self):
        v = self.current()
        if v is None:
            return
        at = self.frame / self.rate
        text, ok = QInputDialog.getText(self, "A note", f"At {clock(at)}:")
        if ok:
            self.lib.add_note(v.path, at, text.strip())
            self._notes()

    def add_region(self):
        v, s = self.current(), self.wave.sel or self.sel_loop
        if v is None or not s:
            self.status.setText("First choose a stretch: drag over the waveform.")
            return
        a, b = s[0] / self.rate, s[1] / self.rate
        text, ok = QInputDialog.getText(self, "A note about a stretch", f"{clock(a)} to {clock(b)}:")
        if ok:
            self.lib.add_note(v.path, a, text.strip(), b)
            self._notes()

    def edit_note(self):
        it = self.list.currentItem()
        if it is None:
            return
        nid, at, till, text = it.data(Qt.UserRole)
        new, ok = QInputDialog.getText(self, "The note", "Text:", text=text)
        if ok:
            self.lib.edit_note(nid, new.strip())
            self._notes()

    def drop_note(self):
        it = self.list.currentItem()
        if it is not None:
            self.lib.drop_note(it.data(Qt.UserRole)[0])
            self._notes()

    def _go_note(self, it):
        nid, at, till, text = it.data(Qt.UserRole)
        if till is not None:
            self.wave.sel = (int(at * self.rate), int(till * self.rate))
            self._chosen(*self.wave.sel)
            self.wave.show_range(*self.wave.sel)
        self.seek(int(at * self.rate))

    def notes_text(self) -> str:
        v = self.current()
        if v is None:
            return ""
        lines = [f"Notes on {v.name} ({os.path.basename(v.path)})", ""]
        for nid, at, till, text in self.notes:
            lines.append(f"{clock(at)}{'–' + clock(till) if till is not None else ''}   {text}")
        return "\n".join(lines) + "\n"

    def copy_notes(self):
        QGuiApplication.clipboard().setText(self.notes_text())
        self.status.setText("The notes are on the clipboard.")

    def save_notes(self, kind: str, path: str = ""):
        v = self.current()
        if v is None:
            return
        if not path:
            base = os.path.splitext(os.path.basename(v.path))[0] + " notes." + kind
            path, _ = QFileDialog.getSaveFileName(self, "Save the notes", os.path.join(os.path.expanduser("~/Documents"), base),
                                                  "Text (*.txt)" if kind == "txt" else "CSV (*.csv)")
        if not path:
            return
        if kind == "csv":
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["file", "from", "to", "from (seconds)", "to (seconds)", "note"])
            for nid, at, till, text in self.notes:
                w.writerow([v.path, clock(at), clock(till) if till is not None else "", f"{at:.3f}", f"{till:.3f}" if till is not None else "", text])
            data = buf.getvalue()
        else:
            data = self.notes_text()
        with open(path, "w", encoding="utf-8-sig" if kind == "csv" else "utf-8", newline="") as f:
            f.write(data)
        self.status.setText(f"Saved: {path}")

    def print_notes(self):
        from PySide6.QtGui import QTextDocument
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter
        pr = QPrinter()
        if QPrintDialog(pr, self).exec():
            doc = QTextDocument()
            doc.setPlainText(self.notes_text())
            doc.print_(pr)

    # ---------------------------------------------------------------- the blind test
    def start_blind(self):
        have = [i for i, v in enumerate(self.versions) if v]
        if len(have) < 2:
            QMessageBox.information(self, "Blind test", "Two versions are needed: A and B, or the first two that are there.")
            return
        n, ok = QInputDialog.getInt(self, "Blind test (ABX)", f"How many times? X is {LETTERS[have[0]]} or {LETTERS[have[1]]}, by chance each time;\n"
                                    "you can hear A, B and X as often as you like (keys A, B, X), then say which X is.", 16, 5, 50)
        if ok:
            self.begin_blind(have[0], have[1], n)

    def begin_blind(self, a: int, b: int, trials: int):
        self.blind = Blind(a, b, trials)
        self.chk_match.setChecked(True)
        self.blind_bar.show()
        self.btn_blind.setEnabled(False)
        self._blind_show()
        self._blind_hear(2)

    def _blind_hear(self, which: int):
        """0: A, 1: B, 2: X"""
        bt = self.blind
        if bt is None or self.engine is None:
            return
        slot = (bt.a, bt.b, bt.x)[which]
        self.sel = slot
        self.engine.cmp_select(slot)
        self._blind_heard = which
        self._blind_show()

    def _blind_show(self):
        bt = self.blind
        if bt is None:
            return
        now = ("A", "B", "X")[getattr(self, "_blind_heard", 2)]
        self.blind_text.setText(f"Round {bt.done + 1} of {bt.trials}: hearing {now}.  A, B and X switch; then say which X is.")
        for c in self.cards:
            c.update()
        self.list.setEnabled(False)

    def answer(self, says_a: bool):
        bt = self.blind
        if bt is None:
            return
        bt.answer(says_a)
        if bt.over:
            p = bt.chance()
            verdict = ("you can tell them apart" if p < .05 else "that's no clear difference: it could be guessing")
            self.stop_blind()
            QMessageBox.information(self, "Blind test", f"{bt.right} of {bt.trials} right.\n\nThe chance of that many by guessing: {p * 100:.1f} %, so {verdict}.")
            self.status.setText(f"Blind test: {bt.right} of {bt.trials} right, {p * 100:.1f} % by guessing.")
            self.last_blind = (bt.right, bt.trials, p)
            return
        self._blind_hear(2)

    def stop_blind(self):
        self.blind = None
        self.blind_bar.hide()
        self.btn_blind.setEnabled(True)
        self.list.setEnabled(True)
        for c in self.cards:
            c.update()
        self.select(self.sel)


__all__ = ["CompareWindow", "Blind", "Version", "clock", "QPainterPath"]
