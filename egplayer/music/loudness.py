"""Studio's meters: loudness by EBU R 128 against a target, true peak, levels on the scale you choose, how alike left and right are,
and the loudness over the song. What's measured comes from the engine (shell/egmeter.h); this only shows it."""
from __future__ import annotations

import time
from operator import itemgetter

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap, QTransform
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from .. import theme
from . import engine as eng
from .ui import font

TARGETS = ((-14.0, "−14 LUFS · streaming"), (-16.0, "−16 · Apple Music, podcasts"), (-23.0, "−23 · broadcast, EBU R 128"),
           (-24.0, "−24 · US broadcast, ATSC A/85"), (-18.0, "−18 · quiet listening"), (-9.0, "−9 · loud masters"))
SCALES = (("ebu9", "EBU +9"), ("ebu18", "EBU +18"), ("k20", "K-20"), ("k14", "K-14"), ("k12", "K-12"), ("vu", "VU"), ("ppm", "PPM"))
POINTS = ((eng.SOURCE, "Decoded", "As the file is decoded (with the loudness matching, if it's on)"),
          (eng.PROCESSED, "Enhanced", "After the equalizer and the sound enhancements, before the volume"),
          (eng.OUTPUT, "Output", "What leaves for the device: after the volume and the peak guard"))
BANDS = ("31", "63", "125", "250", "500", "1k", "2k", "4k", "8k", "16k")
NOTHING = -150.0

BLUE, GREEN, AMBER, RED = QColor("#5a9cff"), QColor("#4cd17a"), QColor("#ffb547"), QColor("#ff5a4c")


def shown(v: float, unit: str = "", digits: int = 1) -> str:
    return "–" if v <= NOTHING else f"{v:.{digits}f}{unit}"


def short_count(n: int) -> str:
    """A count in at most four characters: 950, 9,999, 126k, 1.3M"""
    n = int(n)
    if n < 10000:
        return f"{n:,}"
    if n < 999500:
        return f"{n / 1000:.0f}k"
    return f"{n / 1e6:.1f}M" if n < 9.95e6 else f"{n / 1e6:.0f}M"


def pair(v) -> str:
    """Left and right, as a counter shows them"""
    return f"{int(v[0])}·{int(v[1])}"


SHORTER = {"Highest M": ("Max M", "M"), "Highest S": ("Max S", "S"), "Over 0 dBTP": ("Over 0",), "Measured": ("Time",)}   # shorter, then shortest


class Readings(QWidget):
    """Everything drawn: the numbers, the bars, the history, left and right."""

    def __init__(self, panel: LoudnessPanel):
        super().__init__()
        self.p = panel
        self.setMinimumHeight(372)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAccessibleName("Loudness and levels")
        self._lines: dict | None = None
        self._graph: tuple | None = None

    def sizeHint(self):
        return QSize(320, 372)

    def _history_lines(self, hist: list, cols: int, gl: float, gh: float) -> list[QPainterPath]:
        """The momentary and short-term lines of the history, in seconds and LUFS: the painter scales them to the graph. Made once
        and added to as the history grows: they were made anew from every value, for each paint, and ten values a second for an
        hour (36,000) took the whole of a core. At most two points go to a pixel: where there are more, each group of values is
        drawn as its lowest and its highest, at their own moments, so the line keeps all of its range (a group of two is drawn
        whole). Groups are a power of two long and counted from the first value, so they stay the same while the history grows
        (the line doesn't flicker)."""
        n, b = len(hist), 1
        while n > b * max(1, cols):
            b *= 2
        c = self._lines
        if c is None or c["b"] != b or c["first"] is not hist[0] or c["range"] != (gl, gh) or c["done"] * b > n:
            c = self._lines = {"b": b, "first": hist[0], "range": (gl, gh), "done": 0, "paths": [QPainterPath(), QPainterPath()],
                               "on": [False, False]}
        paths, on = c["paths"], c["on"]

        def add(path: QPainterPath, part: list, j: int, keep: bool) -> bool:
            """A group's values of one kind (j: 1 momentary, 2 short-term) on its line; whether the line goes on after it"""
            if len(part) <= 2:
                pts = [(x[0], x[j]) for x in part]
            else:
                lo, hi = min(part, key=itemgetter(j)), max(part, key=itemgetter(j))
                if lo is hi:                    # all the same: flat across the group
                    lo, hi = part[0], part[-1]
                pts = ((lo[0], lo[j]), (hi[0], hi[j])) if lo[0] <= hi[0] else ((hi[0], hi[j]), (lo[0], lo[j]))
            for t, v in pts:
                if v <= gl:                     # too quiet for the graph: the line breaks
                    keep = False
                    continue
                pt = QPointF(t, min(gh, v))
                path.lineTo(pt) if keep else path.moveTo(pt)
                keep = True
            return keep

        full = n // b
        for g in range(c["done"], full):
            part = hist[g * b:(g + 1) * b]
            on[0] = add(paths[0], part, 1, on[0])
            on[1] = add(paths[1], part, 2, on[1])
        c["done"] = full
        rest = hist[full * b:]
        if not rest:
            return list(paths)
        out = []                                # a group still filling: on copies, not kept
        for k in (0, 1):
            q = QPainterPath(paths[k])
            add(q, rest, k + 1, on[k])
            out.append(q)
        return out

    def _history_picture(self, hist: list, g: QRectF, target: float, gl: float, gh: float, fy) -> QPixmap:
        """The graph of the history, drawn when the history has changed (ten times a second), not for each paint of the meters
        (twenty): the lines, thick and dense after a long time, cost the most of all that's drawn here"""
        dpr = self.devicePixelRatioF()
        key = (len(hist), self.width(), self.height(), dpr, target, theme.WELL)
        c = self._graph
        if c is not None and c[0] == key and c[1] is hist[0] and c[2] is hist[-1]:
            return c[3]
        pm = QPixmap(max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr)))     # all of the widget: on whole pixels
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        p.fillRect(g, QColor(theme.WELL))
        span = max(30.0, hist[-1][0] - hist[0][0])
        t0 = hist[-1][0] - span
        p.setPen(QPen(QColor(255, 255, 255, 60), 1, Qt.DashLine))
        p.drawLine(QPointF(g.left(), fy(target)), QPointF(g.right(), fy(target)))
        sx, sy = g.width() / span, -g.height() / (gh - gl)       # seconds and LUFS to the graph
        to = QTransform(sx, 0, 0, sy, g.left() - t0 * sx, g.bottom() - gl * sy)
        lines = self._history_lines(hist, int(g.width()), gl, gh)
        for path, colour, width in zip(lines, (QColor(142, 166, 255, 70), QColor(142, 166, 255, 230)), (1.0, 1.6)):
            p.setPen(QPen(colour, width))
            p.setBrush(Qt.NoBrush)
            p.drawPath(to.map(path))
        p.end()
        self._graph = (key, hist[0], hist[-1], pm)
        return pm

    def paintEvent(self, _e):
        P, o = self.p, self.p.out
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        W = self.width()
        target = P.target
        # ---- the numbers
        big, small, label = font(22, QFont.DemiBold, mono=True), font(11.5, mono=True), font(10.5)
        cols = ((("Momentary", o.m), ("Short-term", o.s)), (("Integrated", o.i), ("Range", o.lra if o.i > NOTHING else NOTHING)))
        cw = W / 2
        fm = QFontMetricsF(big)
        tp = max(o.tp_max[0], o.tp_max[1]) if P.has else NOTHING
        for c, ((n1, v1), (n2, v2)) in enumerate(cols):
            for r, (name, v) in enumerate(((n1, v1), (n2, v2))):
                x, y = c * cw, r * 50.0
                p.setFont(label)
                p.setPen(QColor(theme.TEXT_DIM))
                p.drawText(QRectF(x, y, cw - 6, 14), Qt.AlignLeft, name)
                if name == "Integrated" and v > NOTHING:       # how far from the target, beside its name
                    d = v - target
                    p.setPen(self._colour(d))
                    p.drawText(QRectF(x, y, cw - 6, 14), Qt.AlignRight, f"{d:+.1f} LU" if abs(d) >= .05 else "on target")
                p.setFont(big)
                lu = name == "Range"
                p.setPen(QColor(theme.TEXT) if lu or v <= NOTHING else self._colour(v - target))
                text = shown(v)
                p.drawText(QRectF(x, y + 12, cw, 30), Qt.AlignLeft | Qt.AlignVCenter, text)
                p.setFont(small)
                p.setPen(QColor(theme.TEXT_DIM))
                p.drawText(QRectF(x + fm.horizontalAdvance(text) + 6, y + 12, cw, 30), Qt.AlignLeft | Qt.AlignVCenter, "LU" if lu else "LUFS")
        p.setFont(small)
        p.setPen(RED if tp > 0 else AMBER if tp > -1 else QColor(theme.TEXT))
        p.drawText(QRectF(0, 100, W, 16), Qt.AlignLeft, f"True peak {shown(tp)} dBTP")
        # ---- bars: M and S on the loudness scale, left and right on the level scale
        top, h = 124.0, 126.0
        lo, hi = (target - 18, target + 9) if P.scale != "ebu18" else (target - 36, target + 18)
        if P.scale not in ("ebu9", "ebu18"):
            lo, hi = target - 18, target + 9
        bw = 22.0
        self._scale_marks(p, QRectF(0, top, 30, h), lo, hi, target, "LU" if True else "")
        for k, (name, v) in enumerate((("M", o.m), ("S", o.s))):
            r = QRectF(34 + k * (bw + 6), top, bw, h)
            self._bar(p, r, v, lo, hi, lambda v: self._colour(v - target), name)
        if P.target_line:
            y = top + h * (1 - (target - lo) / (hi - lo))
            p.setPen(QPen(QColor(255, 255, 255, 160), 1, Qt.DashLine))
            p.drawLine(QPointF(30, y), QPointF(34 + 2 * bw + 8, y))
        lx = 34 + 2 * (bw + 6) + 26
        vals, peaks, llo, lhi, marks, warn = self._levels(o)
        self._scale_marks(p, QRectF(lx - 30, top, 28, h), llo, lhi, None, "", marks)
        for c in (0, 1):
            r = QRectF(lx + c * (bw + 6), top, bw, h)
            self._bar(p, r, vals[c], llo, lhi, warn, "LR"[c], peaks[c])
        # counters beside the bars
        cx = lx + 2 * (bw + 6) + 12
        rows = (("Highest M", shown(o.m_max), False), ("Highest S", shown(o.s_max), False),
                ("Clips", pair(o.clips), sum(o.clips) > 0), ("Over 0 dBTP", pair(o.overs), sum(o.overs) > 0),
                ("Balance", self._balance(o.balance) if P.has else "–", False),
                ("Paused" if P.has and not o.running else "Measured", time.strftime("%H:%M:%S" if o.seconds >= 3600 else "%M:%S", time.gmtime(o.seconds)), P.has and not o.running))
        self._counters(p, QRectF(cx, top, W - cx, 21), rows, label, small, o)
        # ---- the history of the short-term loudness
        g = QRectF(0, 262, W, 64)
        hist = P.history
        if not hist:
            p.fillRect(g, QColor(theme.WELL))
        else:
            gl, gh = target - 24, target + 9
            fy = lambda v: g.bottom() - (max(gl, min(gh, v)) - gl) / (gh - gl) * g.height()
            p.drawPixmap(0, 0, self._history_picture(hist, g, target, gl, gh, fy))
            if o.i > gl:
                p.setPen(QPen(GREEN, 1.2))
                p.drawLine(QPointF(g.left(), fy(o.i)), QPointF(g.right(), fy(o.i)))
        p.setPen(QColor(theme.TEXT_DIM))
        p.setFont(label)
        p.drawText(g.adjusted(4, 2, -4, -2), Qt.AlignLeft | Qt.AlignTop, "Short-term over time")
        # ---- left and right: alike overall, and in each octave
        y = 334.0
        p.drawText(QRectF(0, y, 80, 14), Qt.AlignLeft, "Correlation")
        r = QRectF(80, y + 3, W - 80 - 44, 8)
        p.fillRect(r, QColor(theme.WELL))
        c = max(-1.0, min(1.0, o.corr)) if P.has else 0.0
        mid = r.center().x()
        p.fillRect(QRectF(min(mid, mid + c * r.width() / 2), r.top(), abs(c) * r.width() / 2, r.height()), GREEN if c > .3 else AMBER if c > 0 else RED)
        p.fillRect(QRectF(mid - .5, r.top() - 2, 1, r.height() + 4), QColor(255, 255, 255, 90))
        p.setPen(QColor(theme.TEXT))
        p.setFont(small)
        p.drawText(QRectF(W - 44, y, 44, 14), Qt.AlignRight, f"{c:+.2f}" if P.has else "–")
        bw = (W - 80) / len(BANDS)
        for k, name in enumerate(BANDS):
            v = P.bands[k] if P.bands else None
            cell = QRectF(80 + k * bw + 1, y + 18, bw - 2, 12)
            if v is None:
                p.fillRect(cell, QColor(theme.WELL))
            else:
                col = QColor(GREEN if v > .5 else AMBER if v > 0 else RED)
                col.setAlphaF(.25 + .75 * min(1.0, abs(v)))
                p.fillRect(cell, col)
            p.setPen(QColor(theme.TEXT_DIM))
            p.setFont(font(8.5))
            p.drawText(QRectF(80 + k * bw, y + 30, bw, 10), Qt.AlignCenter, name)
        p.setFont(label)
        p.drawText(QRectF(0, y + 17, 80, 14), Qt.AlignLeft, "by octave")
        p.end()

    def _counters(self, p: QPainter, first: QRectF, rows, label: QFont, small: QFont, o):
        """The counters beside the bars, a name at the left and its value at the right. Where both don't fit side by side, big counts
        are shortened (126k), then the name (Max M), then the name is cut; the value is never drawn over the name. The full counts
        are in the tooltip."""
        lf, sf = QFontMetricsF(label), QFontMetricsF(small)
        avail = first.width()
        fits = lambda a, b: lf.horizontalAdvance(a) + 6 + sf.horizontalAdvance(b) <= avail
        tip, short = [], False
        p.save()
        p.setClipRect(QRectF(first.left(), first.top(), avail, first.height() * len(rows)))   # never over the bars beside
        for k, (a, b, bad) in enumerate(rows):
            values = [b]
            if 2 <= k < 4:     # left·right, then shorter, then the two together
                v = o.clips if k == 2 else o.overs
                values += [f"{short_count(v[0])}·{short_count(v[1])}", short_count(int(v[0]) + int(v[1]))]
                if sum(v):
                    tip.append(f"{a}: {int(v[0]):,} left, {int(v[1]):,} right")
            names = [a, *SHORTER.get(a, ())]
            a, b = next(((x, y) for x in names[:1] for y in values[:2] if fits(x, y)), None) or \
                next(((x, y) for x in names[1:] or names for y in values if fits(x, y)), (names[-1], values[-1]))
            short = short or b != values[0]
            wb = sf.horizontalAdvance(b)
            room = max(0.0, avail - wb - 6)
            y = first.top() + k * first.height()
            p.setFont(label)
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(QRectF(first.left(), y, room, 15), Qt.AlignLeft | Qt.AlignVCenter, lf.elidedText(a, Qt.ElideRight, room))
            p.setFont(small)
            p.setPen(RED if bad and 2 <= k < 4 else AMBER if bad else QColor(theme.TEXT))
            p.drawText(QRectF(first.left(), y, avail, 15), Qt.AlignRight | Qt.AlignVCenter, b)
        p.restore()
        tip = "\n".join(tip) if short else ""      # what was shortened, in full
        if tip != self.toolTip():
            self.setToolTip(tip)

    @staticmethod
    def _colour(d: float) -> QColor:
        return RED if d > 3 else AMBER if d > 1 else GREEN if d > -1 else BLUE

    def _levels(self, o):
        """The left and right bars on the chosen scale: values, peaks, range, marks and colours."""
        P, s = self.p, self.p.scale
        if not P.has:
            return (NOTHING, NOTHING), (NOTHING, NOTHING), -60, 3, (0, -6, -12, -24, -48), lambda v: GREEN
        if s in ("k20", "k14", "k12"):
            k = int(s[1:])
            vals = [o.rms[c] + 3.0103 + k if o.rms[c] > NOTHING else NOTHING for c in (0, 1)]
            peaks = [o.peak[c] + k if o.peak[c] > NOTHING else NOTHING for c in (0, 1)]
            return vals, peaks, -30, k, (k, 4, 0, -10, -20), lambda v: RED if v > 4 else AMBER if v > 0 else GREEN
        if s == "vu":
            vals = [o.vu[c] + 18 if o.vu[c] > NOTHING else NOTHING for c in (0, 1)]
            return vals, (NOTHING, NOTHING), -20, 3, (3, 0, -3, -7, -10, -20), lambda v: RED if v > 0 else GREEN
        if s == "ppm":
            vals = [o.ppm[c] + 18 if o.ppm[c] > NOTHING else NOTHING for c in (0, 1)]
            return vals, (NOTHING, NOTHING), -12, 12, (12, 8, 4, 0, -4, -8, -12), lambda v: RED if v > 9 else AMBER if v > 4 else GREEN
        return [o.tp[c] for c in (0, 1)], [o.tp_max[c] for c in (0, 1)], -60, 3, (0, -6, -12, -24, -48), lambda v: RED if v > 0 else AMBER if v > -1 else GREEN

    def _scale_marks(self, p, r: QRectF, lo, hi, target, unit, marks=None):
        p.setFont(font(8.5, mono=True))
        p.setPen(QColor(theme.TEXT_DIM))
        if marks is None:
            step = 3 if hi - lo <= 30 else 6
            marks = [target + d for d in range(-36, 19, step) if lo <= target + d <= hi]
            label = lambda m: f"{m - target:+.0f}" if m != target else "0"
        else:
            label = lambda m: f"{m:+.0f}" if m else "0"
        for m in marks:
            y = r.top() + r.height() * (1 - (m - lo) / (hi - lo))
            p.drawText(QRectF(r.left(), y - 6, r.width() - 3, 12), Qt.AlignRight | Qt.AlignVCenter, label(m))

    @staticmethod
    def _bar(p, r: QRectF, v, lo, hi, colour, name, peak=NOTHING):
        p.fillRect(r, QColor(theme.WELL))
        if v > NOTHING:
            k = max(0.0, min(1.0, (v - lo) / (hi - lo)))
            p.fillRect(QRectF(r.left(), r.bottom() - r.height() * k, r.width(), r.height() * k), colour(v))
        if peak > NOTHING and peak > lo:
            k = max(0.0, min(1.0, (peak - lo) / (hi - lo)))
            p.fillRect(QRectF(r.left(), r.bottom() - r.height() * k - 1, r.width(), 2), QColor("#ffffff"))
        p.setPen(QColor(theme.TEXT_DIM))
        p.setFont(font(9.5))
        p.drawText(QRectF(r.left(), r.bottom() + 1, r.width(), 12), Qt.AlignCenter, name)

    @staticmethod
    def _balance(b: float) -> str:
        if abs(b) < .1:
            return "middle"
        return f"{abs(b):.1f} {'R' if b > 0 else 'L'}"


class LoudnessPanel(QWidget):
    """The meters and what they're set to."""

    def __init__(self, page):
        super().__init__()
        self.page, self.qs, self.player = page, page.qs, page.player
        self.out = eng.MeterOut()
        for c in (0, 1):
            self.out.tp[c] = self.out.tp_max[c] = self.out.peak[c] = self.out.peak_max[c] = NOTHING
            self.out.vu[c] = self.out.ppm[c] = self.out.rms[c] = NOTHING
        self.out.m = self.out.s = self.out.i = self.out.m_max = self.out.s_max = NOTHING
        self.history: list[tuple[float, float, float]] = []
        self.bands: list[float] | None = None
        self.has = False
        self._eng = None
        self._last_seconds = 0.0
        self._hist_at = 0.0
        self.point = int(self.qs.value("music/meter_point", eng.SOURCE, type=int))
        if self.point not in (0, 1, 2):
            self.point = eng.SOURCE
        self.target = float(self.qs.value("music/meter_target", -14.0, type=float))
        self.scale = str(self.qs.value("music/meter_scale", "ebu9"))
        if self.scale not in dict(SCALES):
            self.scale = "ebu9"
        self.per_song = bool(self.qs.value("music/meter_per_song", True, type=bool))
        self.target_line = True
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(3)
        self.points = []
        for value, name, tip in POINTS:
            b = QPushButton(name)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setAccessibleName(f"Measure: {name}")
            b.clicked.connect(lambda _=False, v=value: self.set_point(v))
            row.addWidget(b, 1)
            self.points.append((value, b))
        lay.addLayout(row)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.target_box = QComboBox()
        self.target_box.setAccessibleName("Loudness target")
        for v, t in TARGETS:
            self.target_box.addItem(t, v)
        if self.target_box.findData(self.target) < 0:
            self.target_box.addItem(f"{self.target:g} LUFS · your own", self.target)
        self.target_box.addItem("Your own…", None)
        self.target_box.activated.connect(self._on_target)
        self.scale_box = QComboBox()
        self.scale_box.setAccessibleName("Scale of the level meters")
        for k, t in SCALES:
            self.scale_box.addItem(t, k)
        self.scale_box.activated.connect(lambda i: self.set_scale(self.scale_box.itemData(i)))
        row.addWidget(self.target_box, 3)
        row.addWidget(self.scale_box, 2)
        lay.addLayout(row)
        self.view = Readings(self)
        lay.addWidget(self.view)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.btn_run = QPushButton("Pause")
        self.btn_reset = QPushButton("Start anew")
        self.song_box = QComboBox()
        self.song_box.setAccessibleName("When the measurement starts anew")
        self.song_box.addItem("Each song", True)
        self.song_box.addItem("Across songs", False)
        for b in (self.btn_run, self.btn_reset):
            b.setAutoDefault(False)
        self.btn_run.setToolTip("Holds the measurement; the music goes on")
        self.btn_reset.setToolTip("Integrated loudness, range, highest values and counters from zero")
        self.btn_run.clicked.connect(self.toggle_run)
        self.btn_reset.clicked.connect(self.reset)
        self.song_box.activated.connect(lambda i: self.set_per_song(self.song_box.itemData(i)))
        row.addWidget(self.btn_run)
        row.addWidget(self.btn_reset)
        row.addWidget(self.song_box, 1)
        lay.addLayout(row)
        self._timer = QTimer(self, interval=50, timeout=self._poll)
        self._show_choices()

    # ---- what it's set to
    def _show_choices(self):
        for v, b in self.points:
            b.setChecked(v == self.point)
        self.target_box.setCurrentIndex(max(0, self.target_box.findData(self.target)))
        self.scale_box.setCurrentIndex(max(0, self.scale_box.findData(self.scale)))
        self.song_box.setCurrentIndex(0 if self.per_song else 1)

    def set_point(self, point: int):
        self.point = point
        self.qs.setValue("music/meter_point", point)
        self.history.clear()
        self._show_choices()
        self._poll()

    def set_target(self, v: float):
        self.target = float(v)
        self.qs.setValue("music/meter_target", self.target)
        if self.target_box.findData(self.target) < 0:
            self.target_box.insertItem(self.target_box.count() - 1, f"{self.target:g} LUFS · your own", self.target)
        self._show_choices()
        self.view.update()

    def _on_target(self, i: int):
        v = self.target_box.itemData(i)
        if v is None:
            from PySide6.QtWidgets import QInputDialog
            got, ok = QInputDialog.getDouble(self, "Loudness target", "Integrated loudness to aim for, in LUFS:", self.target, -40.0, -5.0, 1)
            if ok:
                self.set_target(round(got, 1))
            else:
                self._show_choices()
            return
        self.set_target(v)

    def set_scale(self, s: str):
        self.scale = s
        self.qs.setValue("music/meter_scale", s)
        self._show_choices()
        self.view.update()

    def set_per_song(self, on: bool):
        self.per_song = bool(on)
        self.qs.setValue("music/meter_per_song", self.per_song)
        e = self.player.engine
        if e is not None:
            e.meter_ctl(eng.PER_SONG if self.per_song else eng.ACROSS)
        self._show_choices()
        self.view.update()

    def toggle_run(self):
        e = self.player.engine
        if e is None:
            return
        e.meter_ctl(eng.GO_ON if not self.out.running else eng.PAUSE)
        self._poll()

    def reset(self):
        e = self.player.engine
        if e is not None:
            e.meter_ctl(eng.RESET)
        self.history.clear()
        self._poll()

    # ---- reading
    def showEvent(self, e):
        super().showEvent(e)
        self._timer.start()
        self._poll()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def _poll(self):
        e = self.player.engine
        if e is None:
            self.has = False
            self.view.update()
            return
        if e is not self._eng:      # a new engine: tell it how to measure
            self._eng = e
            e.meter_ctl(eng.PER_SONG if self.per_song else eng.ACROSS)
        o = e.meter(self.point)
        self.out = o
        self.has = o.seconds > 0
        if o.seconds + .05 < self._last_seconds:      # started anew: a new song, or asked for
            self.history.clear()
        self._last_seconds = o.seconds
        now = o.seconds
        if self.has and o.running and now - self._hist_at >= .1:
            self._hist_at = now
            self.history.append((now, o.m, o.s))
            if len(self.history) > 36000:            # an hour at ten a second
                del self.history[:6000]
        elif not self.history:
            self._hist_at = 0.0
        pl = self.player
        self.bands = e.correlation(self.point, 10, 22.0, 22000.0) if pl.playing and not pl.paused else self.bands
        self.btn_run.setText("Go on" if self.has and not o.running else "Pause")
        shown = (bytes(o), self.has, len(self.history), self.bands)      # paused or held, nothing changes: nothing is drawn again
        if shown != self._shown:
            self._shown = shown
            self.view.update()

    _shown = None
