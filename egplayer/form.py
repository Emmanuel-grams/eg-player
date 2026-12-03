"""The pieces the settings pages are made of. A page shows a settings object (enhancements or accessibility) and follows it."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QSlider, QVBoxLayout, QWidget)


class Form:
    """Mixin: builds into self._box from self._settings; self._sync holds what brings the widgets up to date."""

    _label_width = 84

    def _start_form(self, settings):
        self._settings = settings
        self._sync: list = []
        self._last_title = ""

    def _page(self, build, name: str = "enhanceArea") -> QScrollArea:
        box = QWidget()
        self._box = QVBoxLayout(box)
        self._box.setContentsMargins(14, 8, 14, 12)
        self._box.setSpacing(5)
        build()
        self._box.addStretch(1)
        area = QScrollArea()
        area.setObjectName(name)
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setFocusPolicy(Qt.NoFocus)
        area.setWidget(box)
        return area

    def refresh_form(self):
        for f in self._sync:
            f()

    def _title(self, text: str, note: str = ""):
        self._last_title = text
        lab = QLabel(text)
        lab.setObjectName("enhanceTitle")
        self._box.addSpacing(7)
        self._box.addWidget(lab)
        if note:
            self._note(note)

    def _note(self, text: str, indent: int = 0) -> QLabel:
        n = QLabel(text)
        n.setProperty("dim", True)
        n.setWordWrap(True)
        n.setContentsMargins(indent, 0, 0, 0)
        self._box.addWidget(n)
        return n

    def _segments(self, options, get, choose):
        row = QHBoxLayout()
        row.setSpacing(4)
        group = QButtonGroup(self)
        buttons = []
        for value, label in options:
            b = QPushButton(label)
            b.setObjectName("segment")
            b.setAccessibleName(f"{self._last_title}: {label}")
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _=False, v=value: choose(v))
            group.addButton(b)
            buttons.append((value, b))
            row.addWidget(b, 1)
        holder = QWidget()
        holder.setLayout(row)
        row.setContentsMargins(0, 0, 0, 0)
        self._box.addWidget(holder)

        def show():
            now = get()
            group.setExclusive(False)
            for value, b in buttons:
                b.setChecked(value == now)
            group.setExclusive(True)
        self._sync.append(show)

    def _choice(self, key, *options):
        s = self._settings
        self._segments(options, lambda: s[key], lambda v: s.set(key, v))

    def _check(self, key, text, note="") -> QCheckBox:
        s = self._settings
        c = QCheckBox(text)
        c.setFocusPolicy(Qt.NoFocus)
        c.toggled.connect(lambda on: s.set(key, on))
        self._box.addSpacing(5)
        self._box.addWidget(c)
        if note:
            self._note(note, 22)
            c.setAccessibleDescription(note)

        def show():
            c.blockSignals(True)
            c.setChecked(bool(s[key]))
            c.blockSignals(False)
        self._sync.append(show)
        return c

    def _slider(self, key, text, low, high, unit="", step=1) -> QSlider:
        st = self._settings
        row = QHBoxLayout()
        lab, val = QLabel(text), QLabel()
        lab.setFixedWidth(self._label_width)
        val.setFixedWidth(max(46, val.fontMetrics().horizontalAdvance(f"{high}{unit}") + 4))
        val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        val.setProperty("dim", True)
        s = QSlider(Qt.Horizontal)
        s.setRange(low, high)
        s.setSingleStep(step)
        s.setPageStep(max(step, (high - low) // 10))
        s.setAccessibleName(text if text == self._last_title else f"{self._last_title}: {text}")
        s.setFocusPolicy(Qt.NoFocus)
        timer = QTimer(self, singleShot=True, interval=110)
        timer.timeout.connect(lambda: st.set(key, s.value()))

        def moved(v):
            val.setText(f"{v}{unit}")
            timer.start()
        s.valueChanged.connect(moved)
        row.addWidget(lab)
        row.addWidget(s, 1)
        row.addWidget(val)
        self._box.addLayout(row)

        def show():
            if not s.isSliderDown() and not timer.isActive():
                s.blockSignals(True)
                s.setValue(int(st[key]))
                s.blockSignals(False)
                val.setText(f"{int(st[key])}{unit}")
        self._sync.append(show)
        return s

    def _combo(self, key, text, options) -> QComboBox:
        s = self._settings
        row = QHBoxLayout()
        lab = QLabel(text)
        lab.setFixedWidth(self._label_width)
        c = QComboBox()
        c.setAccessibleName(text)
        for value, label in options:
            c.addItem(label, value)
        c.activated.connect(lambda i: s.set(key, c.itemData(i)))
        row.addWidget(lab)
        row.addWidget(c, 1)
        self._box.addLayout(row)
        self._sync.append(lambda: c.setCurrentIndex(max(0, c.findData(s[key]))))
        return c
