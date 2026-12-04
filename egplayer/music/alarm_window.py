"""The Alarm clock window (the alarms, alarm.py) and the card that shows while one rings: Snooze, Stop, or keep listening."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QTime, Qt, QTimer
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QSlider,
                               QSplitter, QTimeEdit, QToolButton, QVBoxLayout, QWidget)

from .. import access, paths
from . import alarm as al
from .ui import font

DAY_SETS = (("Once", []), ("Every day", list(range(7))), ("Weekdays", [0, 1, 2, 3, 4]), ("Weekends", [5, 6]), ("Chosen days", None))


class AlarmWindow(QWidget):
    def __init__(self, page, clock: al.AlarmClock):
        super().__init__(None, Qt.Window)
        self.page, self.clock = page, clock
        self.quitting = False
        self.alarms = [al.Alarm(**vars(a)) for a in clock.alarms]
        self._filling = False
        self.setWindowTitle(f"Alarm clock — {paths.APP_NAME}")
        self.resize(820, 520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        head = QLabel("Alarm clock")
        head.setFont(font(15, QFont.DemiBold))
        self.next = QLabel("")
        self.next.setProperty("dim", True)
        top = QHBoxLayout()
        top.addWidget(head)
        top.addSpacing(8)
        top.addWidget(self.next, 1)
        lay.addLayout(top)
        note = QLabel("Alarms ring while Lyrelight is running, in the notification area too (Settings → General: keep it running "
                      "there). Waking the PC from sleep is in Settings → Music, where Windows allows wake timers.")
        note.setWordWrap(True)
        note.setProperty("dim", True)
        lay.addWidget(note)

        split = QSplitter(Qt.Horizontal)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.setAccessibleName("Alarms")
        self.list.currentRowChanged.connect(self._chosen)
        self.list.itemChanged.connect(self._ticked)
        lv.addWidget(self.list, 1)
        b = QHBoxLayout()
        add = QPushButton("New alarm")
        add.clicked.connect(self._add)
        self.btn_remove = QPushButton("Remove")
        self.btn_remove.clicked.connect(self._remove)
        b.addWidget(add)
        b.addWidget(self.btn_remove)
        b.addStretch(1)
        lv.addLayout(b)
        split.addWidget(left)

        self.edit = QWidget()
        e = QVBoxLayout(self.edit)
        e.setContentsMargins(12, 0, 0, 0)
        e.setSpacing(8)
        row = QHBoxLayout()
        self.time = QTimeEdit()
        self.time.setDisplayFormat("H:mm")
        self.time.setFont(font(20, QFont.DemiBold))
        self.time.setAccessibleName("Time")
        self.time.timeChanged.connect(self._changed)
        self.on = QCheckBox("On")
        self.on.toggled.connect(self._changed)
        row.addWidget(self.time)
        row.addSpacing(12)
        row.addWidget(self.on)
        row.addStretch(1)
        e.addLayout(row)
        days = QHBoxLayout()
        self.day_set = QComboBox()
        self.day_set.setAccessibleName("Which days")
        for t, _d in DAY_SETS:
            self.day_set.addItem(t)
        self.day_set.activated.connect(self._day_set)
        days.addWidget(self.day_set)
        self.day_btns = []
        for i, d in enumerate(al.DAYS):
            x = QToolButton()
            x.setText(d)
            x.setCheckable(True)
            x.setAccessibleName(al.DAY_NAMES[i])
            x.toggled.connect(self._changed)
            self.day_btns.append(x)
            days.addWidget(x)
        days.addStretch(1)
        e.addLayout(days)
        plays = QHBoxLayout()
        plays.addWidget(QLabel("Plays"))
        self.plays = QComboBox()
        self.plays.setAccessibleName("What plays")
        for k, t in al.PLAYS:
            self.plays.addItem(t, k)
        self.plays.activated.connect(self._changed)
        self.playlist = QComboBox()
        self.playlist.setAccessibleName("Playlist")
        for pid, name, _rule in page.lib.playlists():
            self.playlist.addItem(name, pid)
        self.playlist.activated.connect(self._changed)
        plays.addWidget(self.plays)
        plays.addWidget(self.playlist, 1)
        e.addLayout(plays)
        self.fade_on, self.fade = self._slider(e, "Rises gently", "Off: at full sound at once", 1, 30, " min")
        self.vol_on, self.vol = self._slider(e, "Sets the volume", "Off: the volume stays as it is", 5, 100, " %")
        lab = QHBoxLayout()
        lab.addWidget(QLabel("Name"))
        self.label = QLineEdit()
        self.label.setPlaceholderText("Optional, shown when it rings")
        self.label.setAccessibleName("Name of the alarm")
        self.label.textEdited.connect(self._changed)
        lab.addWidget(self.label, 1)
        e.addLayout(lab)
        e.addStretch(1)
        trial = QHBoxLayout()
        self.btn_try = QPushButton("Try it now")
        self.btn_try.setToolTip("It rings now, as it will: Stop ends it")
        self.btn_try.clicked.connect(lambda: self._current() and self.clock.ring.emit(self._current()))
        trial.addWidget(self.btn_try)
        trial.addStretch(1)
        e.addLayout(trial)
        split.addWidget(self.edit)
        split.setSizes([300, 500])
        lay.addWidget(split, 1)
        foot = QHBoxLayout()
        foot.addStretch(1)
        self.btn_save = QPushButton("Save")
        self.btn_save.setProperty("accent", True)
        self.btn_save.clicked.connect(self.save)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        foot.addWidget(self.btn_save)
        foot.addWidget(close)
        lay.addLayout(foot)
        clock.changed.connect(self._next_text)
        self._tick = QTimer(self, interval=20000, timeout=self._next_text)
        access.make_keyboard(self)
        self._fill_list()
        self._next_text()

    def _slider(self, box, text, off_note, lo, hi, unit):
        r = QHBoxLayout()
        c = QCheckBox(text)
        c.setToolTip(off_note)
        s = QSlider(Qt.Horizontal)
        s.setRange(lo, hi)
        s.setAccessibleName(text)
        v = QLabel("")
        v.setMinimumWidth(56)
        s.valueChanged.connect(lambda n: v.setText(f"{n}{unit}"))
        s.valueChanged.connect(self._changed)
        c.toggled.connect(s.setEnabled)
        c.toggled.connect(self._changed)
        r.addWidget(c)
        r.addWidget(s, 1)
        r.addWidget(v)
        box.addLayout(r)
        return c, s

    # ------------------------------------------------------------------ the list
    def _fill_list(self, pick: int = 0):
        self._filling = True
        self.list.clear()
        for a in self.alarms:
            it = QListWidgetItem(self._words(a))
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if a.on else Qt.Unchecked)
            self.list.addItem(it)
        self._filling = False
        self.edit.setEnabled(bool(self.alarms))
        self.btn_remove.setEnabled(bool(self.alarms))
        if self.alarms:
            self.list.setCurrentRow(max(0, min(pick, len(self.alarms) - 1)))
        else:
            self._chosen(-1)

    @staticmethod
    def _words(a: al.Alarm) -> str:
        what = dict(al.PLAYS).get(a.plays, "")
        return f"{a.words()}\n{a.label + ' · ' if a.label else ''}{what}"

    def _current(self) -> al.Alarm | None:
        i = self.list.currentRow()
        return self.alarms[i] if 0 <= i < len(self.alarms) else None

    def _chosen(self, _i):
        a = self._current()
        if a is None:
            return
        self._filling = True
        self.time.setTime(QTime(a.hour, a.minute))
        self.on.setChecked(a.on)
        k = next((i for i, (_t, d) in enumerate(DAY_SETS) if d is not None and sorted(d) == sorted(a.days)), len(DAY_SETS) - 1)
        self.day_set.setCurrentIndex(k)
        for i, x in enumerate(self.day_btns):
            x.setChecked(i in a.days)
        self.plays.setCurrentIndex(max(0, self.plays.findData(a.plays)))
        self.playlist.setCurrentIndex(max(0, self.playlist.findData(a.playlist)))
        self.playlist.setVisible(a.plays == "playlist")
        self.fade_on.setChecked(bool(a.fade))
        self.fade.setValue(a.fade or 3)
        self.fade.setEnabled(bool(a.fade))
        self.vol_on.setChecked(bool(a.volume))
        self.vol.setValue(a.volume or 60)
        self.vol.setEnabled(bool(a.volume))
        self.label.setText(a.label)
        self._filling = False

    def _ticked(self, it: QListWidgetItem):
        if self._filling:
            return
        i = self.list.row(it)
        if 0 <= i < len(self.alarms):
            self.alarms[i].on = it.checkState() == Qt.Checked
            self.alarms[i].once = 0.0
            if i == self.list.currentRow():
                self._filling = True
                self.on.setChecked(self.alarms[i].on)
                self._filling = False

    def _day_set(self, k: int):
        d = DAY_SETS[k][1]
        if d is not None:
            self._filling = True
            for i, x in enumerate(self.day_btns):
                x.setChecked(i in d)
            self._filling = False
        self._changed()

    def _changed(self, *_a):
        a = self._current()
        if self._filling or a is None:
            return
        t = self.time.time()
        a.hour, a.minute = t.hour(), t.minute()
        a.on = self.on.isChecked()
        a.days = [i for i, x in enumerate(self.day_btns) if x.isChecked()]
        a.plays = self.plays.currentData()
        a.playlist = int(self.playlist.currentData() or 0)
        a.fade = self.fade.value() if self.fade_on.isChecked() else 0
        a.volume = self.vol.value() if self.vol_on.isChecked() else 0
        a.label = self.label.text().strip()[:80]
        a.once = 0.0              # a once-only alarm changed: it rings at the next such time
        self.playlist.setVisible(a.plays == "playlist")
        if a.plays == "playlist" and not self.playlist.count():
            self.next.setText("There are no playlists yet: it plays every song, shuffled.")
        k = next((i for i, (_t, d) in enumerate(DAY_SETS) if d is not None and sorted(d) == a.days), len(DAY_SETS) - 1)
        self._filling = True
        self.day_set.setCurrentIndex(k)
        it = self.list.currentItem()
        if it is not None:
            it.setText(self._words(a))
            it.setCheckState(Qt.Checked if a.on else Qt.Unchecked)
        self._filling = False

    def _add(self):
        self.alarms.append(al.Alarm())
        self._fill_list(len(self.alarms) - 1)

    def _remove(self):
        i = self.list.currentRow()
        if 0 <= i < len(self.alarms):
            del self.alarms[i]
            self._fill_list(i)

    # ------------------------------------------------------------------ keeping
    def save(self):
        self.clock.save([al.Alarm(**vars(a)) for a in self.alarms])
        self.alarms = [al.Alarm(**vars(a)) for a in self.clock.alarms]
        self._next_text()
        self.page.tell("Alarms saved. " + self.next.text())

    def _next_text(self):
        nxt = self.clock.next()
        if nxt is None:
            self.next.setText("No alarm is on")
            self._tick.stop()
        else:
            a, t = nxt
            self.next.setText(f"Next: {al.in_words(t, datetime.now())}" + (f" ({a.label})" if a.label else ""))
            if not self._tick.isActive():
                self._tick.start()

    def showEvent(self, e):
        super().showEvent(e)
        self._next_text()


class AlarmCard(QWidget):
    """While an alarm rings: what it is, and Snooze, Stop or keep listening"""

    def __init__(self, page, a: al.Alarm, snooze_minutes: int, on_snooze, on_stop):
        super().__init__(None, Qt.Window | Qt.WindowStaysOnTopHint)
        self.setWindowTitle(f"Alarm — {paths.APP_NAME}")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.quitting = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(10)
        now = datetime.now()
        t = QLabel(f"{now.hour}:{now.minute:02d}")
        t.setFont(font(40, QFont.DemiBold))
        t.setAlignment(Qt.AlignCenter)
        what = QLabel(a.label or "Alarm")
        what.setFont(font(15, QFont.DemiBold))
        what.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)
        lay.addWidget(what)
        b = QHBoxLayout()
        snooze = QPushButton(f"Snooze {snooze_minutes} minutes")
        snooze.setProperty("accent", True)
        snooze.clicked.connect(lambda: (on_snooze(a), self.close()))
        stop = QPushButton("Stop")
        stop.clicked.connect(lambda: (on_stop(), self.close()))
        keep = QPushButton("Keep listening")
        keep.setToolTip("The alarm ends; the music goes on")
        keep.clicked.connect(self.close)
        for x in (snooze, stop, keep):
            b.addWidget(x)
        lay.addLayout(b)
        access.make_keyboard(self)
        self.adjustSize()
        scr = (page.window().screen() if page.window() else None) or QGuiApplication.primaryScreen()
        g = scr.availableGeometry()
        self.move(g.center().x() - self.width() // 2, g.top() + g.height() // 4)
        snooze.setFocus()
