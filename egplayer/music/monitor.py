"""The monitor section (Ctrl+Shift+M): the level in dB, calibrated with pink noise to dB SPL where you sit; dim and silence; mono,
the sides, left or right alone; left and right exchanged; either side turned over. And what the sound's path did: the peak guard,
dither, the converter, the device and how far behind it is, dropouts.

All of it is for listening only: the meters and the analyzer still show the music as it is."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QSlider,
                               QVBoxLayout, QWidget)

from .. import paths
from . import engine as en
from .player import CONVERTER_NAMES, DITHER_NAMES, LOWEST
from .ui import font

MODE_LABELS = (("stereo", "Stereo", "1"), ("mono", "Mono", "2"), ("sides", "Sides", "3"), ("left", "Left", "4"), ("right", "Right", "5"))
MODE_TIPS = {"stereo": "As it is", "mono": "Left and right together: the middle alone", "sides": "Only what differs between left and right",
             "left": "The left channel alone, from both speakers", "right": "The right channel alone, from both speakers"}


class MonitorWindow(QWidget):
    def __init__(self, page):
        super().__init__(None, Qt.Window)
        self.page, self.player = page, page.player
        self.setWindowTitle(f"Monitor section — {paths.APP_NAME}")
        self.setAccessibleName("Monitor section")
        self.quitting = False
        self._showing = False
        self.resize(620, 640)
        pl = self.player
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(6)
        head = QHBoxLayout()
        title = QLabel("Monitor section")
        title.setFont(font(16, QFont.DemiBold))
        head.addWidget(title)
        head.addStretch(1)
        more = QPushButton("Settings…")
        more.setAutoDefault(False)
        more.setToolTip("The peak guard, dither, the converter and the device, in Settings")
        more.clicked.connect(self._settings)
        head.addWidget(more)
        lay.addLayout(head)
        note = QLabel("For listening only: the meters and the analyzer still show the music as it is.")
        note.setProperty("dim", True)
        note.setWordWrap(True)
        lay.addWidget(note)

        # ---- the level
        lay.addWidget(self._section("Level"))
        row = QHBoxLayout()
        self.db = QLabel("")
        self.db.setFont(font(28, QFont.DemiBold))
        self.db.setAccessibleName("Level")
        self.spl = QLabel("")
        self.spl.setProperty("dim", True)
        self.spl.setWordWrap(True)
        row.addWidget(self.db)
        row.addSpacing(14)
        row.addWidget(self.spl, 1)
        lay.addLayout(row)
        row = QHBoxLayout()
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(int(LOWEST * 2) + 1, 0)        # half dB steps
        self.slider.setPageStep(12)
        self.slider.setAccessibleName("Level in dB")
        self.slider.valueChanged.connect(lambda v: self._level(v / 2) if not self._showing else None)
        self.spin = QDoubleSpinBox()
        self.spin.setRange(LOWEST + 0.1, 0.0)
        self.spin.setDecimals(1)
        self.spin.setSingleStep(0.5)
        self.spin.setSuffix(" dB")
        self.spin.setKeyboardTracking(False)
        self.spin.setAccessibleName("Level in dB, typed")
        self.spin.valueChanged.connect(lambda v: self._level(v) if not self._showing else None)
        row.addWidget(self.slider, 1)
        row.addWidget(self.spin)
        lay.addLayout(row)
        row = QHBoxLayout()
        self.dim = self._toggle("Dim", "Down by the amount set in Settings, and back (D)", lambda on: pl.set_dim(on))
        self.silent = self._toggle("Silent", "Silence, and back (M)", lambda on: pl.set_muted(on))
        self.ref = QPushButton("Reference level")
        self.ref.setAutoDefault(False)
        self.ref.setToolTip("Back to the level calibrated below (R)")
        self.ref.clicked.connect(pl.to_reference)
        for b in (self.dim, self.silent, self.ref):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)

        # ---- what's heard
        lay.addWidget(self._section("Listen to"))
        row = QHBoxLayout()
        row.setSpacing(4)
        self.modes = QButtonGroup(self)
        self.mode_b = {}
        for key, text, k in MODE_LABELS:
            b = QPushButton(text)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setAutoDefault(False)
            b.setToolTip(f"{MODE_TIPS[key]} ({k})")
            b.setAccessibleName(f"Listen to: {text}")
            b.clicked.connect(lambda _=False, key=key: pl.set_monitor(mode=key))
            self.modes.addButton(b)
            self.mode_b[key] = b
            row.addWidget(b, 1)
        lay.addLayout(row)
        row = QHBoxLayout()
        self.swap = self._toggle("Exchange left and right", "Left from the right speaker, right from the left (X)", lambda on: pl.set_monitor(swap=on))
        self.flip_l = self._toggle("Turn the left over", "The left channel's polarity turned over (L)", lambda on: pl.set_monitor(flip_left=on))
        self.flip_r = self._toggle("Turn the right over", "The right channel's polarity turned over", lambda on: pl.set_monitor(flip_right=on))
        for b in (self.swap, self.flip_l, self.flip_r):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)

        # ---- calibration
        lay.addWidget(self._section("Calibration"))
        row = QHBoxLayout()
        row.addWidget(QLabel("Pink noise, −20 dBFS RMS:"))
        self.noise_b = {}
        ng = QButtonGroup(self)
        for which, text in ((1, "Left"), (2, "Right"), (3, "Both"), (0, "Off")):
            b = QPushButton(text)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setAutoDefault(False)
            b.setAccessibleName(f"Pink noise: {text}")
            b.clicked.connect(lambda _=False, w=which: pl.set_noise(w))
            ng.addButton(b)
            self.noise_b[which] = b
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("At the reference level it measures"))
        self.cal = QDoubleSpinBox()
        self.cal.setRange(40.0, 120.0)
        self.cal.setDecimals(1)
        self.cal.setSingleStep(0.5)
        self.cal.setSuffix(" dB SPL")
        self.cal.setKeyboardTracking(False)
        self.cal.setAccessibleName("What the noise measures at the reference level, in dB SPL")
        self.cal.valueChanged.connect(self._cal_spl)
        row.addWidget(self.cal)
        row.addStretch(1)
        lay.addLayout(row)
        row = QHBoxLayout()
        self.set_ref = QPushButton("This level is the reference")
        self.set_ref.setAutoDefault(False)
        self.set_ref.clicked.connect(lambda: pl.calibrate(self.cal.value()))
        self.forget = QPushButton("Forget it")
        self.forget.setAutoDefault(False)
        self.forget.clicked.connect(pl.forget_calibration)
        self.cal_now = QLabel("")
        self.cal_now.setProperty("dim", True)
        row.addWidget(self.set_ref)
        row.addWidget(self.forget)
        row.addSpacing(8)
        row.addWidget(self.cal_now, 1)
        lay.addLayout(row)
        how = QLabel("Measure each speaker alone where you sit, with a sound level meter set to C weighting and slow (83 dB SPL is the "
                     "film and broadcast habit; 75-79 for a small room). Turn the level until the meter reads that figure, then make it the "
                     "reference. Music pauses while the noise plays.")
        how.setProperty("dim", True)
        how.setWordWrap(True)
        lay.addWidget(how)

        # ---- the path
        lay.addWidget(self._section("The sound's path"))
        self.path = QLabel("")
        self.path.setWordWrap(True)
        self.path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.path.setAccessibleName("The sound's path")
        lay.addWidget(self.path)
        lay.addStretch(1)

        self._timer = QTimer(self, interval=250, timeout=self.refresh)
        pl.settingsChanged.connect(lambda _k: self.isVisible() and self.refresh())
        keys = (("D", lambda: self.dim.click()), ("M", lambda: self.silent.click()), ("R", pl.to_reference), ("X", lambda: self.swap.click()),
                ("L", lambda: self.flip_l.click()), ("Ctrl+W", self.close), ("Esc", self.close))
        for k, f in keys:
            QShortcut(QKeySequence(k), self, f)
        for key, _t, k in MODE_LABELS:
            QShortcut(QKeySequence(k), self, lambda key=key: pl.set_monitor(mode=key))

    # ---------------------------------------------------------------- pieces
    def _section(self, text: str) -> QLabel:
        lab = QLabel(text)
        lab.setObjectName("enhanceTitle")
        lab.setContentsMargins(0, 8, 0, 0)
        return lab

    def _toggle(self, text: str, tip: str, use) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName("segment")         # lit while on, as the choices are
        b.setCheckable(True)
        b.setAutoDefault(False)
        b.setToolTip(tip)
        b.toggled.connect(lambda on: use(on) if not self._showing else None)
        return b

    def _level(self, db: float):
        self.player.set_level_db(db)
        self.refresh()

    def _cal_spl(self, v: float):
        if not self._showing:
            pl = self.player
            pl.cal_spl = v
            pl.qs.setValue("music/cal_spl", v)
            self.refresh()

    def _settings(self):
        w = self.page.window()
        if hasattr(w, "show_settings"):
            w.show_settings("Music")

    # ---------------------------------------------------------------- showing
    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()
        self._timer.start()

    def hideEvent(self, e):
        self._timer.stop()
        if self.player.noise and not self.quitting:
            self.player.set_noise(0)        # the noise only while it's looked at
        super().hideEvent(e)

    def closeEvent(self, e):
        e.accept()

    def refresh(self):
        pl = self.player
        if pl.engine is not None and not pl._timer.isActive():
            pl._poll()
        s = pl.state
        self._showing = True
        try:
            db = pl.level_db()
            self.db.setText("Silent" if pl.muted or db is None else f"{db + (pl.dim_db if pl.dimmed else 0):.1f} dB")
            spl = pl.spl()
            self.spl.setText(f"{spl:.1f} dB SPL for pink noise at −20 dBFS" if spl is not None else
                             "Not calibrated: see below." if pl.cal_db is None else "")
            if not self.slider.isSliderDown():
                self.slider.setValue(round((db if db is not None else LOWEST) * 2))
            if not self.spin.hasFocus():
                self.spin.setValue(db if db is not None else LOWEST + 0.1)
            self.dim.setText(f"Dim {pl.dim_db:.0f} dB".replace("-", "−"))
            self.dim.setChecked(pl.dimmed)
            self.silent.setChecked(pl.muted)
            self.ref.setEnabled(pl.cal_db is not None)
            m = pl.monitor
            for key, b in self.mode_b.items():
                b.setChecked(m["mode"] == key)
            self.swap.setChecked(m["swap"])
            self.flip_l.setChecked(m["flip_left"])
            self.flip_r.setChecked(m["flip_right"])
            for w, b in self.noise_b.items():
                b.setChecked(pl.noise == w)
            if not self.cal.hasFocus():
                self.cal.setValue(pl.cal_spl)
            self.forget.setEnabled(pl.cal_db is not None)
            self.cal_now.setText(f"The reference is {pl.cal_db:.1f} dB on the level." if pl.cal_db is not None else "")
            self.path.setText(self.path_text(s))
        finally:
            self._showing = False

    def path_text(self, s) -> str:
        pl = self.player
        lines = []
        if not pl.guard:
            lines.append("Peak guard: off" + (f". {s.overs} samples went beyond full scale in this song." if s.overs else "."))
        else:
            lines.append("Peak guard: " + (pl.guard_text(s) if s.out_rate else "on") + ".")
        if pl.monitor_on() or pl.dimmed:
            heard = ", ".join(x for x in (pl.monitor_text(), f"dimmed {pl.dim_db:.0f} dB" if pl.dimmed else "") if x)
            lines.append(f"Monitor: {heard[:1].upper() + heard[1:]}. For listening only: the meters and an export take the music as it is.")
        lines.append(f"Dither: {DITHER_NAMES[pl.dither]}, where the device takes fewer than 32 bits and the sound has been changed.")
        conv = f"Converter: {CONVERTER_NAMES[pl.converter]}"
        if s.out_rate and s.rate and s.rate != s.out_rate:
            conv += f", now {s.rate / 1000:g} to {s.out_rate / 1000:g} kHz"
        lines.append(conv + ". " + ("The device takes each song's rate." if pl.follow else "The device keeps its own rate."))
        if s.out_rate:
            how = {en.EXCLUSIVE: "exclusive", en.ASIO: "ASIO", en.SHARED: "through Windows' mixer"}.get(s.kind, "")
            bits = en.ASIO_TYPES.get(s.asio_type, f"{s.out_bits}-bit") if s.kind == en.ASIO else f"{s.out_bits}-bit"
            extra = f", a buffer of {s.buf_frames} frames" if s.buf_frames and s.kind != en.SHARED else ""
            lines.append(f"Output: {s.device}, {how}, {bits}, {s.out_rate / 1000:g} kHz{extra}; {pl.delay_text(s)}.")
            lines.append("Dropouts since it opened: " + (str(s.dropouts) if s.dropouts else "none") + ".")
        else:
            lines.append("Output: " + (f"ASIO, {pl.asio}" if pl.asio else "exclusive" if pl.exclusive else "through Windows' mixer") + ", not open now.")
        return "\n".join(lines)


__all__ = ["MonitorWindow"]
