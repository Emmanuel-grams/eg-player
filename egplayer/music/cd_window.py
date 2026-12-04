"""The Audio CD window: what's on the disc in a drive, playing it, and copying it to files, checked against the CUETools database
when that's switched on (cd.py)."""
from __future__ import annotations

import os
import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QPlainTextEdit, QProgressBar, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import access, paths
from ..version import DEFAULT_UPDATE_SOURCE, __version__
from . import cd
from . import convert as cv
from .ui import count, font

AGENT = f"Lyrelight/{__version__} ( https://github.com/{DEFAULT_UPDATE_SOURCE} )"
PATTERNS = ("{albumartist}/{album}/{track} {title}", "{album}/{track} {title}", "{track} {title}", "{artist} - {title}")
GOOD, BAD = "#56c28a", "#ff6b5e"


def _time(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 60}:{s % 60:02d}"


class CdWindow(QWidget):
    _read = Signal(object, str)          # Toc or None, why not
    _progress = Signal(int, int, str)
    _done = Signal(object)
    _looked = Signal(object, str)

    def __init__(self, page):
        super().__init__(None, Qt.Window)
        self.page, self.qs = page, page.qs
        self.setWindowTitle(f"Audio CD — {paths.APP_NAME}")
        self.resize(940, 680)
        self.quitting = False
        self.toc: cd.Toc | None = None
        self.drive = None
        self.meta: cd.Meta | None = None
        self.report: cd.Report | None = None
        self._busy = False
        self._cancel = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        top = QHBoxLayout()
        head = QLabel("Audio CD")
        head.setFont(font(15, QFont.DemiBold))
        top.addWidget(head)
        top.addStretch(1)
        self.drives = QComboBox()
        self.drives.setAccessibleName("Drive")
        top.addWidget(self.drives)
        self.btn_read = QPushButton("Read the disc")
        self.btn_read.clicked.connect(self.read_disc)
        self.btn_eject = QPushButton("Eject")
        self.btn_eject.clicked.connect(self._eject)
        top.addWidget(self.btn_read)
        top.addWidget(self.btn_eject)
        lay.addLayout(top)
        self.state = QLabel("")
        self.state.setWordWrap(True)
        self.state.setProperty("dim", True)
        lay.addWidget(self.state)

        names = QHBoxLayout()
        self.album = QLineEdit()
        self.album.setPlaceholderText("Album")
        self.album.setAccessibleName("Album")
        self.artist = QLineEdit()
        self.artist.setPlaceholderText("Artist")
        self.artist.setAccessibleName("Artist")
        self.year = QLineEdit()
        self.year.setPlaceholderText("Year")
        self.year.setAccessibleName("Year")
        self.year.setMaximumWidth(70)
        self.btn_look = QPushButton("Look up online")
        self.btn_look.setToolTip("Names from the CUETools database: the disc's table of contents goes to db.cue.tools")
        self.btn_look.clicked.connect(self.look_up)
        for w in (self.album, self.artist, self.year, self.btn_look):
            names.addWidget(w)
        names.setStretch(0, 3)
        names.setStretch(1, 2)
        lay.addLayout(names)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["", "Title", "Artist", "Length", "Copy"])
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        h.setSectionResizeMode(2, QHeaderView.Stretch)
        h.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAccessibleName("Tracks")
        self.table.cellDoubleClicked.connect(lambda r, _c: self.play(r))
        lay.addWidget(self.table, 2)

        opts = QHBoxLayout()
        self.btn_play = QPushButton("Play")
        self.btn_play.clicked.connect(lambda: self.play(max(0, self.table.currentRow())))
        opts.addWidget(self.btn_play)
        opts.addSpacing(16)
        opts.addWidget(QLabel("Copy as"))
        self.fmt = QComboBox()
        self.fmt.setAccessibleName("Format of the copies")
        for k, (name, _e, lossless) in cv.FORMATS.items():
            self.fmt.addItem(name + ("" if lossless else "  (lossy)"), k)
        self.fmt.setCurrentIndex(max(0, self.fmt.findData(str(self.qs.value("cd/fmt", "flac")))))
        self.fmt.currentIndexChanged.connect(self._fmt_changed)
        opts.addWidget(self.fmt)
        self.quality = QComboBox()
        self.quality.setAccessibleName("Quality")
        opts.addWidget(self.quality)
        self.secure = QCheckBox("Secure")
        self.secure.setToolTip("Every part read twice, and again where the two differ: two to three times slower, and sure")
        self.secure.setChecked(self.qs.value("cd/secure", True, type=bool))
        self.secure.toggled.connect(lambda v: self.qs.setValue("cd/secure", bool(v)))
        opts.addWidget(self.secure)
        opts.addStretch(1)
        lay.addLayout(opts)
        where = QHBoxLayout()
        where.addWidget(QLabel("Into"))
        self.folder = QLineEdit(str(self.qs.value("cd/folder", "") or os.path.join(os.path.expanduser("~"), "Music")))
        self.folder.setAccessibleName("Folder for the copies")
        pick = QPushButton("Choose…")
        pick.clicked.connect(self._pick)
        self.pattern = QComboBox()
        self.pattern.setEditable(True)
        self.pattern.setAccessibleName("Names of the copies")
        self.pattern.setToolTip("Tokens: " + " ".join("{" + t + "}" for t in cv.TOKENS) + ". A / makes a folder.")
        self.pattern.addItems(PATTERNS)
        self.pattern.setCurrentText(str(self.qs.value("cd/pattern", PATTERNS[0])))
        for w in (self.folder, pick, QLabel("named"), self.pattern):
            where.addWidget(w)
        where.setStretch(1, 2)
        where.setStretch(4, 2)
        self.btn_copy = QPushButton("Copy")
        self.btn_copy.setProperty("accent", True)
        self.btn_copy.setDefault(True)
        self.btn_copy.clicked.connect(self.copy)
        where.addWidget(self.btn_copy)
        lay.addLayout(where)

        foot = QHBoxLayout()
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setMaximumHeight(8)
        self.bar.hide()
        self.btn_stop = QPushButton("Stop")
        self.btn_stop.hide()
        self.btn_stop.clicked.connect(lambda: setattr(self, "_cancel", True))
        self.btn_offset = QPushButton("")
        self.btn_offset.hide()
        self.btn_offset.clicked.connect(self._take_offset)
        foot.addWidget(self.status, 1)
        foot.addWidget(self.bar, 1)
        foot.addWidget(self.btn_offset)
        foot.addWidget(self.btn_stop)
        lay.addLayout(foot)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setAccessibleName("Report of the copy")
        self.log.setFont(font(11, mono=True))
        self.log.hide()
        lay.addWidget(self.log, 1)

        self._read.connect(self._on_read)
        self._progress.connect(self._on_progress)
        self._done.connect(self._on_done)
        self._looked.connect(self._on_looked)
        self._fmt_changed()
        self.fill_drives()
        access.make_keyboard(self)

    # ---------------------------------------------------------------- the disc
    def fill_drives(self):
        self.drives.clear()
        for d in cd.drives():
            self.drives.addItem(f"Drive {d}", d)
        none = self.drives.count() == 0
        for w in (self.drives, self.btn_read, self.btn_eject):
            w.setEnabled(not none)
        if none:
            self._empty("There's no CD or DVD drive on this PC. One that plugs in by USB works too: it shows here once it's in.")
        elif self.toc is None:
            self.read_disc()

    def _empty(self, text: str):
        self.toc = None
        self.table.setRowCount(0)
        self.state.setText(text)
        self._buttons()

    def _buttons(self):
        have = self.toc is not None and not self._busy
        for w in (self.btn_play, self.btn_copy, self.btn_look, self.album, self.artist, self.year):
            w.setEnabled(have)
        self.btn_look.setEnabled(have and self._online())

    def _online(self) -> bool:
        return self.qs.value("online/ctdb_on", False, type=bool)

    def read_disc(self):
        letter = self.drives.currentData()
        if not letter or self._busy:
            return
        self.state.setText(f"Reading what's on the disc in {letter}…")
        self.table.setRowCount(0)
        self.page.stop_cd()
        if self.drive is not None:
            self.drive.close()
        self.drive = cd.Drive(letter)
        d = self.drive

        def work():
            try:
                toc = d.toc()
                self._emit(self._read, toc, "")
            except cd.CdError as e:
                self._emit(self._read, None, str(e))
        threading.Thread(target=work, daemon=True).start()

    def _on_read(self, toc, why):
        if toc is None:
            self._empty(f"No audio CD to read: {why}.")
            return
        self.toc, self.meta, self.report = toc, None, None
        self.album.setText(toc.album)
        self.artist.setText(toc.artist)
        self.year.setText("")
        self.log.hide()
        self.btn_offset.hide()
        a = toc.audio
        self.table.setRowCount(len(a))
        for i, t in enumerate(a):
            chk = QTableWidgetItem(f"{t.number}")
            chk.setFlags(chk.flags() | Qt.ItemIsUserCheckable)
            chk.setCheckState(Qt.Checked)
            self.table.setItem(i, 0, chk)
            self.table.setItem(i, 1, QTableWidgetItem(t.title or f"Track {t.number}"))
            self.table.setItem(i, 2, QTableWidgetItem(t.artist or ""))
            ln = QTableWidgetItem(_time(toc.seconds(t)))
            ln.setFlags(ln.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(i, 3, ln)
            self.table.setItem(i, 4, QTableWidgetItem(""))
        data = " and a data part" if len(a) < len(toc.tracks) else ""
        self.state.setText(f"{count(len(a), 'track')}{data}, {_time(toc.samples() / cd.RATE)}." +
                           ("" if toc.album else " The disc has no names in it: type them, or look them up online."))
        self._buttons()
        if self._online() and not toc.album:
            self.look_up()

    def _eject(self):
        self.page.stop_cd()
        if self.drive is not None:
            self.drive.eject()
        else:
            letter = self.drives.currentData()
            if letter:
                cd.Drive(letter).eject()
        self._empty("Ejected.")

    # ---------------------------------------------------------------- names
    def look_up(self):
        if self.toc is None:
            return
        if not self._online():
            self.status.setText("Looking up online is off: Settings → Music → Online.")
            return
        toc = self.toc
        self.status.setText("Asking the CUETools database…")

        def work():
            try:
                self._emit(self._looked, cd.lookup(toc, AGENT), "")
            except cd.CdError as e:
                self._emit(self._looked, None, str(e))
        threading.Thread(target=work, daemon=True).start()

    def _on_looked(self, answer, why):
        if answer is None:
            self.status.setText(f"Not looked up: {why}.")
            return
        n = len(self.toc.audio) if self.toc else 0
        metas = [m for m in answer.meta if len(m.tracks) == n] or answer.meta
        if not metas:
            self.status.setText("The CUETools database doesn't know this disc's names.")
            return
        m = self.meta = metas[0]
        self.album.setText(m.album)
        self.artist.setText(m.artist)
        self.year.setText(m.year[:4])
        for i, (title, artist) in enumerate(m.tracks[:self.table.rowCount()]):
            self.table.item(i, 1).setText(title)
            self.table.item(i, 2).setText(artist if artist and artist != m.artist else "")
        mine = [e for e in answer.entries if self.toc and e.toc == self.toc.ctdb_toc()]
        self.status.setText(f"Names from {m.source or 'the CUETools database'}" +
                            (f"; {sum(e.confidence for e in mine)} people's copies of it are known" if mine else ""))

    def _fields(self, t: cd.Track) -> dict:
        i = [x.number for x in self.toc.audio].index(t.number)
        title = self.table.item(i, 1).text().strip() if self.table.item(i, 1) else ""
        artist = (self.table.item(i, 2).text().strip() if self.table.item(i, 2) else "") or self.artist.text().strip()
        f = {"title": title or f"Track {t.number}", "artist": artist, "album": self.album.text().strip(),
             "albumartist": self.artist.text().strip(), "track": str(t.number), "tracks": str(len(self.toc.audio)),
             "year": self.year.text().strip()}
        if self.meta is not None and self.meta.source == "musicbrainz" and self.meta.id:
            f["mb_album"] = self.meta.id
        if self.meta is not None and self.meta.discs > 1:
            f["disc"], f["discs"] = str(self.meta.disc), str(self.meta.discs)
        return {k: v for k, v in f.items() if v}

    # ---------------------------------------------------------------- playing
    def play(self, row: int):
        if self.toc is None or self._busy:
            return
        rows = [self._fields(t) for t in self.toc.audio]
        self.page.play_cd(self.drives.currentData(), self.toc, rows, row, int(self.qs.value("cd/offset", 0, type=int)))

    # ---------------------------------------------------------------- copying
    def _fmt_changed(self):
        k = self.fmt.currentData()
        self.quality.clear()
        for v, t in cv.QUALITY.get(k, ()):
            self.quality.addItem(t, v)
        self.quality.setVisible(k in cv.QUALITY)

    def _pick(self):
        d = QFileDialog.getExistingDirectory(self, "Where the copies go", self.folder.text())
        if d:
            self.folder.setText(d)

    def copy(self):
        if self.toc is None or self._busy:
            return
        numbers = [self.toc.audio[i].number for i in range(self.table.rowCount())
                   if self.table.item(i, 0).checkState() == Qt.Checked]
        if not numbers:
            self.status.setText("Tick the tracks to copy.")
            return
        folder = self.folder.text().strip() or os.path.join(os.path.expanduser("~"), "Music")
        pattern = self.pattern.currentText().strip() or PATTERNS[0]
        fmt, q = self.fmt.currentData(), self.quality.currentData() or ""
        for k, v in (("fmt", fmt), ("folder", folder), ("pattern", pattern)):
            self.qs.setValue("cd/" + k, v)
        self.page.stop_cd()
        fields = {t.number: self._fields(t) for t in self.toc.audio}
        offset = int(self.qs.value("cd/offset", 0, type=int))
        secure = self.secure.isChecked()
        ask = (lambda toc: cd.lookup(toc, AGENT)) if self._online() else None
        self._busy, self._cancel = True, False
        self._buttons()
        self.btn_stop.show()
        self.btn_offset.hide()
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.bar.show()
        self.log.hide()
        for i in range(self.table.rowCount()):
            self.table.setItem(i, 4, QTableWidgetItem(""))
        toc, drive = self.toc, self.drive

        def work():
            rep = None
            try:
                rep = cd.copy(drive, toc, numbers, fmt, folder, pattern, lambda t: fields[t.number], offset, secure, ask, q,
                              lambda d, n, text: self._emit(self._progress, d, n, text), lambda: self._cancel or self.quitting)
                self._save(rep, folder)
            finally:
                self._emit(self._done, rep)
        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _save(rep: cd.Report, folder: str):
        made = [c.path for c in rep.tracks if c.path and not c.error]
        if not made:
            return
        where = os.path.dirname(made[0])
        name = os.path.basename(where) or "CD"
        for ext, text in ((".cue", rep.cue), (".log", rep.log)):
            p = os.path.join(where, name + ext)
            k = 2
            while os.path.exists(p):
                p = os.path.join(where, f"{name} ({k}){ext}")
                k += 1
            try:
                with open(p, "w", encoding="utf-8-sig", newline="\r\n") as f:
                    f.write(text)
            except OSError:
                pass

    @staticmethod
    def _emit(sig, *a):
        try:
            sig.emit(*a)
        except RuntimeError:
            pass

    def _on_progress(self, done, total, text):
        self.bar.setValue(int(1000 * done / max(1, total)))
        self.status.setText(f"Copying: {text}…")

    def _on_done(self, rep):
        self._busy = False
        self.btn_stop.hide()
        self.bar.hide()
        self._buttons()
        if rep is None:
            self.status.setText("The copy stopped with an error.")
            return
        self.report = rep
        nums = [t.number for t in self.toc.audio] if self.toc else []
        for c in rep.tracks:
            i = nums.index(c.track.number) if c.track.number in nums else -1
            if i < 0:
                continue
            if c.error:
                text, color = f"Not copied: {c.error}", BAD
            elif c.unsure:
                text, color = f"{count(len(c.unsure), 'sector')} never read the same twice", BAD
            elif c.same is True:
                text, color = "✓ the same as in the CUETools database", GOOD
            elif c.same is False:
                text, color = "Differs from the CUETools database", BAD
            else:
                text, color = "Copied" + (" (read more than twice in places)" if c.differed else ""), None
            it = QTableWidgetItem(text)
            it.setToolTip(c.path)
            if color:
                it.setForeground(QColor(color))
            self.table.setItem(i, 4, it)
        v = rep.verdict
        text = v.words() if v is not None else (f"Copied, not compared: {rep.asked}." if rep.asked else
                                                 "Copied. Comparing with the CUETools database is off (Settings → Music → Online).")
        if self._cancel:
            text = "Stopped. " + text
        self.status.setText(text)
        access.announce(self, text)
        if v is not None and v.offset:
            new = int(self.qs.value("cd/offset", 0, type=int)) + v.offset
            self.btn_offset.setText(f"Use {new:+d} as the read offset")
            self.btn_offset.setProperty("offset", new)
            self.btn_offset.show()
        self.log.setPlainText(rep.log)
        self.log.show()
        made = [c.path for c in rep.tracks if c.path and not c.error]
        if made:
            self.page.converted(made)

    def _take_offset(self):
        new = int(self.btn_offset.property("offset") or 0)
        self.qs.setValue("cd/offset", new)
        self.btn_offset.hide()
        self.status.setText(f"The read offset is {new:+d} samples now (Settings → Music → Audio CDs). Copy again for exact copies.")

    def closeEvent(self, e):
        if self._busy and not self.quitting:
            self._cancel = True
        super().closeEvent(e)
