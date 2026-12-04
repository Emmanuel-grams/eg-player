"""The Copy to a phone or USB window (Music → Copy to a phone or USB): songs, liked songs and playlists onto a USB drive, a memory
card, a phone or any folder, converted where the other end can't play them (carry.py). Nothing is copied twice; every copy is
checked; only what Lyrelight copied there is ever removed."""
from __future__ import annotations

import os
import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QProgressBar, QPushButton, QRadioButton, QVBoxLayout, QWidget)

from .. import access, paths
from . import carry as ca
from . import convert as cv
from . import db
from .ui import count, font

PATTERNS = (ca.PATTERN, "{artist}/{album}/{track} {title}", "{album}/{track} {title}", "{artist} - {title}")
LOSSY = [k for k, v in cv.FORMATS.items() if not v[2]] + ["flac"]


class CarryWindow(QWidget):
    _found = Signal(object, object)          # drives, phones
    _planned = Signal(object)
    _progress = Signal(int, int, object)
    _done = Signal(object, object)           # plan, playlists written

    def __init__(self, page):
        super().__init__(None, Qt.Window)
        self.page, self.qs, self.lib = page, page.qs, page.lib
        self.setWindowTitle(f"Copy to a phone or USB — {paths.APP_NAME}")
        self.resize(940, 640)
        self.quitting = False
        self._busy = False
        self._cancel = False
        self.chosen: list = []                 # library rows given when it was opened
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        head = QLabel("Copy to a phone or USB")
        head.setFont(font(15, QFont.DemiBold))
        lay.addWidget(head)
        note = QLabel("Songs go as they are where the other end plays them, and are converted where it doesn't. What's there already "
                      "isn't copied again; every copy is checked. Only songs Lyrelight copied there are ever removed.")
        note.setWordWrap(True)
        note.setProperty("dim", True)
        lay.addWidget(note)
        cols = QHBoxLayout()
        cols.setSpacing(18)
        lay.addLayout(cols, 1)

        # ---- what
        left = QVBoxLayout()
        cols.addLayout(left, 1)
        t = QLabel("What")
        t.setFont(font(13, QFont.DemiBold))
        left.addWidget(t)
        self.use_chosen = QCheckBox("The songs chosen")
        self.use_liked = QCheckBox("Liked songs")
        left.addWidget(self.use_chosen)
        left.addWidget(self.use_liked)
        left.addWidget(QLabel("Playlists"))
        self.lists = QListWidget()
        self.lists.setAccessibleName("Playlists to copy")
        left.addWidget(self.lists, 1)

        # ---- where and how
        right = QGridLayout()
        right.setHorizontalSpacing(8)
        right.setVerticalSpacing(8)
        cols.addLayout(right, 1)
        t = QLabel("Where")
        t.setFont(font(13, QFont.DemiBold))
        right.addWidget(t, 0, 0, 1, 3)
        self.to_drive = QRadioButton("A USB drive or memory card")
        self.drive = QComboBox()
        self.drive.setAccessibleName("Drive")
        self.to_phone = QRadioButton("A phone")
        self.phone = QComboBox()
        self.phone.setAccessibleName("Phone")
        self.to_folder = QRadioButton("A folder")
        self.folder = QLineEdit(str(self.qs.value("carry/folder", "") or ""))
        self.folder.setAccessibleName("Folder")
        pick = QPushButton("Choose…")
        pick.setAutoDefault(False)
        pick.clicked.connect(self._pick)
        again = QPushButton("Look again")
        again.setAutoDefault(False)
        again.setToolTip("For drives and phones connected since")
        again.clicked.connect(self._look)
        right.addWidget(self.to_drive, 1, 0)
        right.addWidget(self.drive, 1, 1)
        right.addWidget(again, 1, 2)
        right.addWidget(self.to_phone, 2, 0)
        right.addWidget(self.phone, 2, 1, 1, 2)
        right.addWidget(self.to_folder, 3, 0)
        right.addWidget(self.folder, 3, 1)
        right.addWidget(pick, 3, 2)
        right.addWidget(QLabel("Into the folder"), 4, 0)
        self.under = QLineEdit(str(self.qs.value("carry/under", "Music") or ""))
        self.under.setAccessibleName("Folder on it")
        self.under.setToolTip("Under the drive's or the phone's top: Music, say. Empty: at the top.")
        right.addWidget(self.under, 4, 1, 1, 2)
        t = QLabel("How")
        t.setFont(font(13, QFont.DemiBold))
        right.addWidget(t, 5, 0, 1, 3)
        right.addWidget(QLabel("It plays"), 6, 0)
        self.plays = QComboBox()
        self.plays.setAccessibleName("What it plays")
        for k, (words, _) in ca.PLAYS.items():
            self.plays.addItem(words, k)
        right.addWidget(self.plays, 6, 1, 1, 2)
        right.addWidget(QLabel("The others become"), 7, 0)
        self.fmt = QComboBox()
        self.fmt.setAccessibleName("Format for the others")
        for k in LOSSY:
            self.fmt.addItem(cv.FORMATS[k][0], k)
        self.quality = QComboBox()
        self.quality.setAccessibleName("Quality")
        self.fmt.currentIndexChanged.connect(self._fmt_changed)
        right.addWidget(self.fmt, 7, 1)
        right.addWidget(self.quality, 7, 2)
        self.shrink = QCheckBox("Make lossless songs smaller too")
        self.shrink.setToolTip("FLAC, WAV and the like become the format above, to take less room")
        right.addWidget(self.shrink, 8, 0, 1, 3)
        right.addWidget(QLabel("Named"), 9, 0)
        self.pattern = QComboBox()
        self.pattern.setEditable(True)
        self.pattern.setAccessibleName("Names of the copies")
        self.pattern.setToolTip("Tokens: " + " ".join("{" + t + "}" for t in cv.TOKENS) + ". A / makes a folder.")
        self.pattern.addItems(PATTERNS)
        right.addWidget(self.pattern, 9, 1, 1, 2)
        self.with_lists = QCheckBox("Copy the playlists as playlists (.m3u8) too")
        self.remove = QCheckBox("Remove songs copied there before that aren't chosen now")
        self.remove.setToolTip("Only songs Lyrelight copied there, never anything else. Not on phones.")
        right.addWidget(self.with_lists, 10, 0, 1, 3)
        right.addWidget(self.remove, 11, 0, 1, 3)
        right.setRowStretch(12, 1)
        right.setColumnStretch(1, 1)

        self.problems = QListWidget()
        self.problems.setAccessibleName("Songs that weren't copied")
        self.problems.setMaximumHeight(120)
        self.problems.hide()
        lay.addWidget(self.problems)
        foot = QHBoxLayout()
        self.status = QLabel("")
        self.status.setProperty("dim", True)
        self.status.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setMaximumHeight(8)
        self.bar.hide()
        self.btn_stop = QPushButton("Stop")
        self.btn_stop.hide()
        self.btn_stop.clicked.connect(lambda: setattr(self, "_cancel", True))
        self.btn_go = QPushButton("Copy")
        self.btn_go.setDefault(True)
        self.btn_go.setProperty("accent", True)
        self.btn_go.clicked.connect(self.start)
        foot.addWidget(self.status, 1)
        foot.addWidget(self.bar, 1)
        foot.addWidget(self.btn_stop)
        foot.addWidget(self.btn_go)
        lay.addLayout(foot)

        q = self.qs
        self.plays.setCurrentIndex(max(0, self.plays.findData(str(q.value("carry/plays", "phone")))))
        self.fmt.setCurrentIndex(max(0, self.fmt.findData(str(q.value("carry/fmt", "aac")))))
        self._fmt_changed()
        self.quality.setCurrentIndex(max(0, self.quality.findData(str(q.value("carry/quality", "256")))))
        self.shrink.setChecked(q.value("carry/shrink", False, type=bool))
        self.pattern.setCurrentText(str(q.value("carry/pattern", ca.PATTERN)))
        self.with_lists.setChecked(q.value("carry/playlists", True, type=bool))
        self.remove.setChecked(False)          # each time asked for anew
        {"phone": self.to_phone, "folder": self.to_folder}.get(str(q.value("carry/to", "drive")), self.to_drive).setChecked(True)
        self._found.connect(self._on_found)
        self._planned.connect(self._on_planned)
        self._progress.connect(self._on_progress)
        self._done.connect(self._on_done)
        self._fill_lists()
        self._look()
        access.make_keyboard(self)

    # ---------------------------------------------------------------- what
    def add_rows(self, rows):
        self.chosen = list(rows)
        self.use_chosen.setText(f"The songs chosen ({count(len(self.chosen), 'song')})")
        self.use_chosen.setEnabled(bool(self.chosen))
        self.use_chosen.setChecked(bool(self.chosen))

    def _fill_lists(self):
        self.lists.clear()
        self.add_rows(self.chosen)
        liked = len(self.lib.ids("s.fav > 0 AND " + db.MUSIC))
        self.use_liked.setText(f"Liked songs ({count(liked, 'song')})")
        self.use_liked.setEnabled(liked > 0)
        for pid, name, _rule in self.lib.playlists():
            it = QListWidgetItem(name)
            it.setData(Qt.UserRole, pid)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Unchecked)
            self.lists.addItem(it)

    def _songs(self):
        """The rows to copy, each once, and the playlists chosen with theirs"""
        rows, seen, lists = [], set(), {}

        def add(r):
            if r.uid not in seen:
                seen.add(r.uid)
                rows.append(r)
        if self.use_chosen.isChecked():
            for r in self.chosen:
                add(r)
        if self.use_liked.isChecked():
            ids = self.lib.ids("s.fav > 0 AND " + db.MUSIC)
            got = self.lib.rows(ids)
            for i in ids:
                if i in got:
                    add(got[i])
        for k in range(self.lists.count()):
            it = self.lists.item(k)
            if it.checkState() == Qt.Checked:
                pl = self.page._playlist_rows(it.data(Qt.UserRole))
                lists[it.text()] = pl
                for r in pl:
                    add(r)
        return rows, lists

    # ---------------------------------------------------------------- where
    def _look(self):
        self.drive.clear()
        self.drive.addItem("Looking…", None)
        self.phone.clear()
        self.phone.addItem("Looking…", None)

        def work():
            from . import mtp
            try:
                d = ca.drives()
            except OSError:
                d = []
            self._emit(self._found, d, mtp.devices())
        threading.Thread(target=work, daemon=True).start()

    def _on_found(self, drives, phones):
        self.drive.clear()
        for root, name, free, total in drives:
            self.drive.addItem(f"{name} ({root[:2]}), {ca.size_words(free)} free of {ca.size_words(total)}", root)
        if not drives:
            self.drive.addItem("None connected", None)
        self.phone.clear()
        for dev, storage, path in phones:
            self.phone.addItem(f"{dev}: {storage}", (path, f"{dev}: {storage}"))
        if not phones:
            self.phone.addItem("None connected (unlock the phone and choose File transfer on it)", None)

    def _pick(self):
        d = QFileDialog.getExistingDirectory(self, "Copy into", self.folder.text() or os.path.expanduser("~"))
        if d:
            self.folder.setText(os.path.normpath(d))
            self.to_folder.setChecked(True)

    def _fmt_changed(self):
        k = self.fmt.currentData()
        self.quality.clear()
        for q, words in cv.QUALITY.get(k, ()):
            self.quality.addItem(words, q)
        self.quality.setEnabled(bool(cv.QUALITY.get(k)))

    def _options(self) -> ca.Options:
        return ca.Options(str(self.plays.currentData()), str(self.fmt.currentData()), str(self.quality.currentData() or ""),
                          self.shrink.isChecked(), self.pattern.currentText().strip() or ca.PATTERN, self.with_lists.isChecked(),
                          self.remove.isChecked())

    def _where(self):
        """(root on this PC, phone's (path, name) or None); root None if there's nowhere chosen"""
        under = self.under.text().strip().strip("\\/")
        if self.to_phone.isChecked():
            ph = self.phone.currentData()
            if not ph:
                return None, None
            from . import mtp
            return os.path.join(str(paths.temp_dir()), "lyrelight-phone-" + os.path.basename(mtp.record_path(ph[0], under))), ph
        base = self.drive.currentData() if self.to_drive.isChecked() else self.folder.text().strip()
        if not base:
            return None, None
        return os.path.join(base, under) if under else base, None

    # ---------------------------------------------------------------- copying
    def start(self):
        if self._busy:
            return
        rows, lists = self._songs()
        if not rows:
            self.status.setText("Choose songs, liked songs or playlists to copy.")
            return
        root, phone = self._where()
        if root is None:
            self.status.setText("Choose where to copy to.")
            return
        o = self._options()
        q = self.qs
        for k, v in (("plays", o.plays), ("fmt", o.fmt), ("quality", o.quality), ("shrink", o.shrink), ("pattern", o.pattern),
                     ("playlists", o.playlists), ("folder", self.folder.text()), ("under", self.under.text()),
                     ("to", "phone" if phone else "folder" if self.to_folder.isChecked() else "drive")):
            q.setValue("carry/" + k, v)
        self._busy, self._cancel = True, False
        self._lists = lists if o.playlists else {}
        self._phone = phone
        self.btn_go.setEnabled(False)
        self.btn_stop.show()
        self.problems.clear()
        self.problems.hide()
        self.status.setText(f"Looking at {count(len(rows), 'song')}…")
        songs = [ca.song_of(r) for r in rows]

        def work():
            try:
                if phone:
                    from . import mtp
                    os.makedirs(root, exist_ok=True)
                    p = ca.plan(songs, root, o, phone=mtp.record_path(phone[0], self.under.text().strip().strip("\\/")))
                else:
                    os.makedirs(root, exist_ok=True)
                    p = ca.plan(songs, root, o)
            except OSError as e:
                p = e
            self._emit(self._planned, p)
        threading.Thread(target=work, daemon=True).start()

    def _on_planned(self, p):
        if isinstance(p, OSError):
            self._finish(f"It can't be copied there: {p.strerror or p}")
            return
        if p.free >= 0 and p.needed > p.free - 16 * 1024 ** 2:
            self._finish(f"{p.words()}. That's about {ca.size_words(p.needed - p.free)} more than is free there: choose fewer "
                         "songs, or make them smaller.")
            return
        self.status.setText(p.words())
        if not p.todo and not p.remove and not self._lists:
            self._finish(p.words() + ".")
            return
        self.bar.setRange(0, max(1, len(p.todo) * (2 if self._phone else 1)))
        self.bar.setValue(0)
        self.bar.show()
        phone = self._phone

        def work():
            if phone:
                from . import mtp
                under = self.under.text().strip().strip("\\/")
                ca.run_phone(p, phone[0], under, mtp.record_path(phone[0], under), self._step, lambda: self._cancel)
                written = []
                if self._lists:
                    os.makedirs(p.root, exist_ok=True)
                    files = ca.write_playlists(p.root, self._lists, p.tasks)
                    got = mtp.send(phone[0], under, [(f, os.path.basename(f), os.path.getsize(f)) for f in files]) if files else {}
                    written = [f for f in files if not got.get(os.path.basename(f))]
            else:
                ca.run(p, self._step, lambda: self._cancel)
                written = ca.write_playlists(p.root, self._lists, p.tasks) if self._lists and not self._cancel else []
            self._emit(self._done, p, written)
        threading.Thread(target=work, daemon=True).start()

    def _step(self, done, total, task):
        self._emit(self._progress, done, total, task)

    def _on_progress(self, done, total, task):
        self.bar.setMaximum(max(1, total))
        self.bar.setValue(done)
        self.status.setText(f"{done:,} of {total:,}: {os.path.basename(task.rel)}")

    def _on_done(self, p, written):
        bad = [t for t in p.tasks if t.state == "failed"]
        done = sum(t.state == "done" for t in p.tasks)
        there = sum(t.state == "there" for t in p.tasks)
        for t in bad:
            QListWidgetItem(f"{t.song.fields.get('title') or os.path.basename(t.song.path)}: {t.error}", self.problems)
        self.problems.setVisible(bool(bad))
        words = [f"{count(done, 'song')} copied" if done else "", f"{there:,} there already" if there else "",
                 f"{count(len(p.remove), 'song')} removed" if p.remove else "", f"{count(len(written), 'playlist')}" if written else "",
                 f"{count(len(bad), 'song')} not copied" if bad else "", "stopped" if self._cancel else ""]
        self._finish(", ".join(w for w in words if w).capitalize() + ".")

    def _finish(self, text: str):
        self._busy = False
        self.btn_go.setEnabled(True)
        self.btn_stop.hide()
        self.bar.hide()
        self.status.setText(text)

    @staticmethod
    def _emit(sig, *a):
        try:
            sig.emit(*a)
        except RuntimeError:          # the window went meanwhile
            pass

    def closeEvent(self, e):
        self._cancel = True
        super().closeEvent(e)
