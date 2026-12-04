"""The Convert window: songs into another format, a few at a time, and a CUE sheet's songs into files of their own. Originals are
never changed; lossless copies are checked against them, to the sample (convert.py)."""
from __future__ import annotations

import os
import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QProgressBar,
                               QPushButton, QRadioButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import access, paths, theme
from . import convert as cv
from .ui import count, font

AUDIO = "Sound (" + " ".join("*." + x for x in sorted(paths.MUSIC_EXTS)) + ");;Everything (*)"
PATTERNS = ("{artist} - {title}", "{albumartist}/{album}/{track} {title}", "{album}/{track} {title}", "{file}")


class ConvertWindow(QWidget):
    _progress = Signal(int, int, object)
    _done = Signal(object)

    def __init__(self, page):
        super().__init__(None, Qt.Window)
        self.page, self.qs = page, page.qs
        self.setWindowTitle(f"Convert — {paths.APP_NAME}")
        self.resize(920, 620)
        self.quitting = False
        self._cancel = False
        self._busy = False
        self.sources: list[cv.Source] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        head = QLabel("Convert")
        head.setFont(font(15, QFont.DemiBold))
        lay.addWidget(head)
        self.note = QLabel("Copies in another format; the originals stay as they are. Lossless to lossless keeps every sample, and each "
                           "copy is checked against its original.")
        self.note.setWordWrap(True)
        self.note.setProperty("dim", True)
        lay.addWidget(self.note)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Song", "Now", "Copy"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAccessibleName("Songs to convert")
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        for text, slot in (("Add files…", self._add_files), ("Add a folder…", self._add_folder), ("Remove", self._remove),
                           ("Clear", self._clear)):
            b = QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)

        opts = QHBoxLayout()
        opts.addWidget(QLabel("Into"))
        self.fmt = QComboBox()
        self.fmt.setAccessibleName("Format")
        for k, (name, _ext, lossless) in cv.FORMATS.items():
            self.fmt.addItem(name + ("" if lossless else "  (lossy)"), k)
        self.fmt.currentIndexChanged.connect(self._fmt_changed)
        opts.addWidget(self.fmt)
        self.quality = QComboBox()
        self.quality.setAccessibleName("Quality")
        opts.addWidget(self.quality)
        self.check = QCheckBox("Check each lossless copy against its original")
        self.check.setChecked(self.qs.value("convert/check", True, type=bool))
        self.check.toggled.connect(lambda v: self.qs.setValue("convert/check", bool(v)))
        opts.addWidget(self.check)
        opts.addStretch(1)
        lay.addLayout(opts)

        where = QHBoxLayout()
        self.beside = QRadioButton("Beside the originals")
        self.inside = QRadioButton("In a folder:")
        self.folder = QLineEdit(str(self.qs.value("convert/folder", "") or os.path.join(os.path.expanduser("~"), "Music", "Converted")))
        self.folder.setAccessibleName("Folder for the copies")
        pick = QPushButton("Choose…")
        pick.setAutoDefault(False)
        pick.clicked.connect(self._pick_folder)
        self.pattern = QComboBox()
        self.pattern.setEditable(True)
        self.pattern.setAccessibleName("Names of the copies")
        self.pattern.setToolTip("Tokens: " + " ".join("{" + t + "}" for t in cv.TOKENS) + ". A / makes a folder.")
        self.pattern.addItems(PATTERNS)
        self.pattern.setCurrentText(str(self.qs.value("convert/pattern", PATTERNS[1])))
        (self.inside if self.qs.value("convert/inside", False, type=bool) else self.beside).setChecked(True)
        for w in (self.beside, self.inside, self.folder, pick, QLabel("named"), self.pattern):
            where.addWidget(w)
        where.setStretch(2, 1)
        where.setStretch(5, 1)
        lay.addLayout(where)

        foot = QHBoxLayout()
        self.status = QLabel("")
        self.status.setProperty("dim", True)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setMaximumHeight(8)
        self.bar.hide()
        self.btn_stop = QPushButton("Stop")
        self.btn_stop.hide()
        self.btn_stop.clicked.connect(lambda: setattr(self, "_cancel", True))
        self.btn_go = QPushButton("Convert")
        self.btn_go.setDefault(True)
        self.btn_go.setProperty("accent", True)
        self.btn_go.clicked.connect(self.start)
        foot.addWidget(self.status, 1)
        foot.addWidget(self.bar, 1)
        foot.addWidget(self.btn_stop)
        foot.addWidget(self.btn_go)
        lay.addLayout(foot)
        i = self.fmt.findData(str(self.qs.value("convert/fmt", "flac")))
        self.fmt.setCurrentIndex(max(0, i))
        self._fmt_changed()
        self._progress.connect(self._on_progress)
        self._done.connect(self._on_done)
        access.make_keyboard(self)

    # ---------------------------------------------------------------- what's in it
    def add_rows(self, rows, split: bool = False):
        """Songs from the library (rows); split: a CUE sheet's songs, each into a file beside the sheet"""
        for r in rows:
            if r.sub:
                f = cv.cue_fields(r)
                self.sources.append(cv.Source(r.path, r.sub, float(r.begin or 0.0), float(r.finish or 0.0), f))
            else:
                self.sources.append(cv.Source(r.path))
        if split:
            self.beside.setChecked(True)
            self.pattern.setCurrentText("{track} {title}")
            self.note.setText("Each song of the CUE sheet into a file of its own, cut at its sample: together they're the whole again. "
                              "The sheet and its file stay as they are.")
        self._fill()

    def add_files(self, files: list[str]):
        self.sources += [cv.Source(f) for f in files if os.path.isfile(f)]
        self._fill()

    def _add_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Songs to convert", str(self.qs.value("convert/last", "") or ""), AUDIO)
        if files:
            self.qs.setValue("convert/last", os.path.dirname(files[0]))
            self.add_files(files)

    def _add_folder(self):
        d = QFileDialog.getExistingDirectory(self, "A folder of songs to convert", str(self.qs.value("convert/last", "") or ""))
        if not d:
            return
        found = []
        for root, subs, names in os.walk(d):
            subs.sort(key=str.casefold)
            found += [os.path.join(root, n) for n in sorted(names, key=str.casefold) if n.rpartition(".")[2].lower() in paths.MUSIC_EXTS]
            if len(found) > 20000:
                break
        self.add_files(found)

    def _remove(self):
        for i in sorted({x.row() for x in self.table.selectedIndexes()}, reverse=True):
            del self.sources[i]
        self._fill()

    def _clear(self):
        self.sources.clear()
        self._fill()

    def _pick_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Where the copies go", self.folder.text())
        if d:
            self.folder.setText(d)
            self.inside.setChecked(True)

    def _fmt_changed(self):
        k = self.fmt.currentData()
        self.quality.clear()
        for v, t in cv.QUALITY.get(k, ()):
            self.quality.addItem(t, v)
        self.quality.setVisible(k in cv.QUALITY)
        want = str(self.qs.value(f"convert/q_{k}", "") or "")
        i = self.quality.findData(want)
        if i >= 0:
            self.quality.setCurrentIndex(i)
        self.check.setEnabled(cv.FORMATS[k][2])

    def _fill(self):
        self.table.setRowCount(len(self.sources))
        for i, s in enumerate(self.sources):
            name = (s.fields.get("title") if s.sub else "") or os.path.basename(s.path)
            a = QTableWidgetItem(name)
            a.setToolTip(s.path)
            self.table.setItem(i, 0, a)
            self.table.setItem(i, 1, QTableWidgetItem(os.path.splitext(s.path)[1].lstrip(".").upper() + (f"  (song {s.sub})" if s.sub else "")))
            self.table.setItem(i, 2, QTableWidgetItem(""))
        self.status.setText(count(len(self.sources), "song") if self.sources else "Add songs, or right-click songs and choose Convert.")
        self.btn_go.setEnabled(bool(self.sources) and not self._busy)

    # ---------------------------------------------------------------- converting
    def start(self):
        if self._busy or not self.sources:
            return
        k = self.fmt.currentData()
        q = self.quality.currentData() or ""
        inside = self.inside.isChecked()
        folder = self.folder.text().strip() if inside else ""
        pattern = self.pattern.currentText().strip() or PATTERNS[0]
        for key, v in (("fmt", k), (f"q_{k}", q), ("inside", inside), ("folder", self.folder.text().strip()), ("pattern", pattern)):
            self.qs.setValue("convert/" + key, v)
        taken: set = set()
        jobs = []
        for s in self.sources:
            if s.sub and not folder:   # a CUE sheet's song: beside the sheet, by the pattern
                out = cv.target(s, k, os.path.dirname(s.path), pattern if pattern != PATTERNS[1] else "{track} {title}", taken)
            else:
                out = cv.target(s, k, folder, pattern, taken)
            jobs.append(cv.Job(s, out, k, q, self.check.isChecked()))
        self._jobs = jobs
        self._busy, self._cancel = True, False
        self.btn_go.setEnabled(False)
        self.btn_stop.show()
        self.bar.setRange(0, len(jobs))
        self.bar.setValue(0)
        self.bar.show()
        self.status.setText(f"Converting {count(len(jobs), 'song')}…")
        threading.Thread(target=self._work, args=(jobs,), daemon=True).start()

    def _work(self, jobs):
        try:
            cv.run(jobs, progress=lambda d, n, j: self._emit(self._progress, d, n, j), cancel=lambda: self._cancel or self.quitting)
        finally:
            self._emit(self._done, jobs)

    @staticmethod
    def _emit(sig, *a):
        try:
            sig.emit(*a)
        except RuntimeError:   # the window went away
            pass

    def _on_progress(self, done, total, job):
        self.bar.setValue(done)
        i = self._jobs.index(job) if job in self._jobs else -1
        if i >= 0:
            self._show(i, job)

    def _show(self, i: int, j: cv.Job):
        if j.error:
            text, color = f"Not converted: {j.error}", theme.BAD
        else:
            text = os.path.relpath(j.out, os.path.dirname(j.source.path)) if not self.inside.isChecked() else j.out
            text += "  ✓ the same to the sample" if j.checked else ""
            text += f"  ({j.note})" if j.note else ""
            color = None
        it = QTableWidgetItem(text)
        it.setToolTip(j.out if not j.error else j.error)
        if color:
            it.setForeground(QColor(color))
        self.table.setItem(i, 2, it)

    def _on_done(self, jobs):
        self._busy = False
        self.btn_stop.hide()
        self.bar.hide()
        for i, j in enumerate(jobs):
            self._show(i, j)
        good = [j for j in jobs if not j.error]
        bad = len(jobs) - len(good)
        checked = sum(1 for j in good if j.checked)
        text = f"{count(len(good), 'copy', 'copies')} made" + (f", {checked} checked to the sample" if checked else "") + \
               (f"; {bad} not converted" if bad else "") + (" (stopped)" if self._cancel else "")
        self.status.setText(text)
        access.announce(self, text)
        self.btn_go.setEnabled(bool(self.sources))
        if good and self.page is not None:
            self.page.converted([j.out for j in good])

    def closeEvent(self, e):
        if self._busy and not self.quitting:
            self._cancel = True
        super().closeEvent(e)
