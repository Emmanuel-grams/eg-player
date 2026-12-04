"""The Deliver window: export songs as they're heard or to a loudness target, and check files for faults, with a report."""
from __future__ import annotations

import os
import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QProgressBar, QPushButton, QScrollArea, QTabWidget,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import access, paths, theme
from . import deliver as dv
from .ui import font

FORMAT_NAMES = (("wav", "WAV"), ("flac", "FLAC"), ("aiff", "AIFF"), ("mp3", "MP3"), ("aac", "AAC (.m4a)"), ("opus", "Opus"))
RATES = ((0, "As the source"), (44100, "44.1 kHz"), (48000, "48 kHz"), (88200, "88.2 kHz"), (96000, "96 kHz"), (192000, "192 kHz"))
BITS = ((16, "16 bits"), (24, "24 bits"), (32, "32 bits, floating point"))
DITHERS = (("tpdf", "Dither: TPDF"), ("shaped", "Dither: shaped (quieter to the ear)"), ("none", "No dither"))
LOUD = (("heard", "As you hear it (with the loudness matching)"), ("as_is", "As it is in the file"), ("target", "To a loudness target"))
AUDIO = "Sound (" + " ".join("*." + x for x in sorted(paths.MUSIC_EXTS)) + ");;Everything (*)"


class DeliverWindow(QWidget):
    _progress = Signal(int, int, str)
    _done = Signal(object, str)

    def __init__(self, page):
        super().__init__(None, Qt.Window)
        self.page, self.qs, self.player, self.lib = page, page.qs, page.player, page.lib
        self.setWindowTitle(f"Export and check — {paths.APP_NAME}")
        self.resize(1080, 700)
        self.quitting = False
        self._cancel = False
        self._busy = False
        self.results: list = []
        self.reports: list = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._export_tab(), "Export")
        self.tabs.addTab(self._check_tab(), "Check files")
        lay.addWidget(self.tabs, 1)
        row = QHBoxLayout()
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setMaximumHeight(8)
        self.bar.hide()
        self.status = QLabel("")
        self.status.setProperty("dim", True)
        self.btn_stop = QPushButton("Stop")
        self.btn_stop.hide()
        self.btn_stop.clicked.connect(lambda: setattr(self, "_cancel", True))
        row.addWidget(self.status, 1)
        row.addWidget(self.bar, 1)
        row.addWidget(self.btn_stop)
        lay.addLayout(row)
        self._progress.connect(self._on_progress)
        self._done.connect(self._on_done)
        self._load()
        access.make_keyboard(self)

    # ---------------------------------------------------------------- building
    def _files(self, title: str, add_folder: bool):
        box = QWidget()
        l = QVBoxLayout(box)
        l.setContentsMargins(0, 0, 0, 0)
        t = QLabel(title)
        t.setFont(font(12, QFont.DemiBold))
        lst = QListWidget()
        lst.setSelectionMode(QAbstractItemView.ExtendedSelection)
        lst.setAccessibleName(title)
        row = QHBoxLayout()
        add = QPushButton("Add files…")
        add.clicked.connect(lambda: self._add_files(lst))
        row.addWidget(add)
        if add_folder:
            fol = QPushButton("Add a folder…")
            fol.clicked.connect(lambda: self._add_folder(lst))
            row.addWidget(fol)
        rem = QPushButton("Remove")
        rem.clicked.connect(lambda: [lst.takeItem(lst.row(i)) for i in lst.selectedItems()])
        row.addWidget(rem)
        row.addStretch(1)
        l.addWidget(t)
        l.addWidget(lst, 1)
        l.addLayout(row)
        return box, lst

    def _combo(self, items, name, slot=None) -> QComboBox:
        c = QComboBox()
        c.setAccessibleName(name)
        for v, t in items:
            c.addItem(t, v)
        c.activated.connect(lambda _i: (self._save(), self._enable(), slot and slot()))
        return c

    def _check(self, text, tip="") -> QCheckBox:
        c = QCheckBox(text)
        if tip:
            c.setToolTip(tip)
        c.toggled.connect(lambda _on: (self._save(), self._enable()))
        return c

    def _export_tab(self) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        left, self.songs = self._files("Songs to export", False)
        h.addWidget(left, 2)
        form = QWidget()
        f = QFormLayout(form)
        f.setLabelAlignment(Qt.AlignRight)
        self.fmt = self._combo(FORMAT_NAMES, "Format")
        self.rate = self._combo(RATES, "Rate")
        self.bits = self._combo(BITS, "Bits")
        self.dither = self._combo(DITHERS, "Dither")
        self.quality = self._combo([], "Quality")
        f.addRow("Format", self.fmt)
        f.addRow("Rate", self.rate)
        f.addRow("Bits", self.bits)
        f.addRow("", self.dither)
        f.addRow("Quality", self.quality)
        self.c_eq = self._check("Equalizer and parametric filters")
        self.c_fx = self._check("Sound enhancements")
        self.c_aids = self._check("Balance, mono and crossfeed", "Listening aids: usually not part of what's delivered")
        hear = QVBoxLayout()
        for c in (self.c_eq, self.c_fx, self.c_aids):
            hear.addWidget(c)
        f.addRow("As you hear it", hear)
        self.loud = self._combo(LOUD, "Loudness")
        f.addRow("Loudness", self.loud)
        self.target, self.ceiling = QDoubleSpinBox(), QDoubleSpinBox()
        for s, lo, hi, suf, name in ((self.target, -40, -5, " LUFS", "Target"), (self.ceiling, -6, 0, " dBTP", "True peak at most")):
            s.setRange(lo, hi)
            s.setDecimals(1)
            s.setSingleStep(.5)
            s.setSuffix(suf)
            s.setAccessibleName(name)
            s.valueChanged.connect(lambda _v: self._save())
        tr = QHBoxLayout()
        tr.addWidget(self.target)
        tr.addWidget(QLabel("at most"))
        tr.addWidget(self.ceiling)
        tr.addStretch(1)
        f.addRow("Target", tr)
        self.c_limit = self._check("Reach it with a limiter (otherwise turned down to stay under the peak)")
        self.c_album = self._check("One gain for all of them, as an album")
        f.addRow("", self.c_limit)
        f.addRow("", self.c_album)
        self.c_tags = self._check("Tags and cover from the original")
        f.addRow("Tags", self.c_tags)
        self.c_bwf = self._check("Broadcast WAV (bext)")
        self.desc, self.origin = QLineEdit(), QLineEdit()
        self.desc.setPlaceholderText("Description")
        self.origin.setPlaceholderText("Who made it")
        for e in (self.desc, self.origin):
            e.textChanged.connect(lambda _t: self._save())
        self.c_cues = self._check("Notes as cue points")
        bw = QVBoxLayout()
        bw.addWidget(self.c_bwf)
        bw.addWidget(self.desc)
        bw.addWidget(self.origin)
        bw.addWidget(self.c_cues)
        f.addRow("WAV", bw)
        self.pattern = QLineEdit()
        self.pattern.setToolTip("{title} {artist} {album} {track} {disc} {year} {genre} {file}")
        self.pattern.textChanged.connect(lambda _t: (self._save(), self._example()))
        self.example = QLabel("")
        self.example.setProperty("dim", True)
        f.addRow("Names", self.pattern)
        f.addRow("", self.example)
        self.folder = QLineEdit()
        self.folder.textChanged.connect(lambda _t: self._save())
        choose = QPushButton("Choose…")
        choose.clicked.connect(self._choose_folder)
        fr = QHBoxLayout()
        fr.addWidget(self.folder, 1)
        fr.addWidget(choose)
        f.addRow("Folder", fr)
        self.c_replace = self._check("Replace the originals (each is kept beside it first, as “… (original)”)")
        f.addRow("", self.c_replace)
        self.btn_export = QPushButton("Export")
        self.btn_export.setProperty("accent", True)
        self.btn_export.clicked.connect(self.start_export)
        self.out_list = QListWidget()
        self.out_list.setAccessibleName("What was exported")
        self.out_list.setMaximumHeight(120)
        self.out_list.itemDoubleClicked.connect(lambda it: it.data(Qt.UserRole) and self.page.show_file(it.data(Qt.UserRole)))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(form)
        right = QVBoxLayout()
        right.addWidget(scroll, 1)
        right.addWidget(self.btn_export)
        right.addWidget(self.out_list)
        h.addLayout(right, 3)
        return w

    def _check_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        top = QHBoxLayout()
        left, self.files = self._files("Files to check", True)
        left.setMaximumHeight(200)
        top.addWidget(left, 1)
        opts = QFormLayout()
        self.profile = self._combo([(k, v[0]) for k, v in dv.PROFILES.items()], "Profile")
        self.who = QLineEdit()
        self.who.setPlaceholderText("Your name or studio, on the report")
        self.who.textChanged.connect(lambda _t: self._save())
        opts.addRow("Against", self.profile)
        opts.addRow("By", self.who)
        self.btn_check = QPushButton("Check")
        self.btn_check.setProperty("accent", True)
        self.btn_check.clicked.connect(self.start_check)
        save_csv, save_pdf = QPushButton("Save as CSV…"), QPushButton("Save as PDF…")
        save_csv.clicked.connect(lambda: self.save_report("csv"))
        save_pdf.clicked.connect(lambda: self.save_report("pdf"))
        br = QHBoxLayout()
        br.addWidget(self.btn_check)
        br.addWidget(save_csv)
        br.addWidget(save_pdf)
        opts.addRow("", br)
        top.addLayout(opts, 1)
        v.addLayout(top)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["File", "Verdict", "LUFS", "LRA", "dBTP", "Findings"])
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAccessibleName("Report")
        v.addWidget(self.table, 1)
        return w

    # ---------------------------------------------------------------- settings
    def _load(self):
        self._loading = True
        g = lambda k, d, t: self.qs.value("music/export_" + k, d, type=t)
        for box, key, d, t in ((self.fmt, "fmt", "flac", str), (self.rate, "rate", 0, int), (self.bits, "bits", 24, int), (self.dither, "dither", "tpdf", str),
                               (self.loud, "loudness", "heard", str), (self.profile, "profile", "streaming", str)):
            box.setCurrentIndex(max(0, box.findData(g(key, d, t))))
        self._fill_quality()
        self.quality.setCurrentIndex(max(0, self.quality.findData(g("quality", "", str))))
        for c, key, d in ((self.c_eq, "eq", True), (self.c_fx, "fx", True), (self.c_aids, "aids", False), (self.c_limit, "limit", False), (self.c_album, "album", False),
                          (self.c_tags, "tags", True), (self.c_bwf, "bwf", False), (self.c_cues, "cues", True), (self.c_replace, "replace", False)):
            c.blockSignals(True)
            c.setChecked(g(key, d, bool))
            c.blockSignals(False)
        self.target.setValue(g("target", -14.0, float))
        self.ceiling.setValue(g("ceiling", -1.0, float))
        for e, key, d in ((self.pattern, "pattern", "{artist} - {title}"), (self.folder, "folder", ""), (self.desc, "desc", ""), (self.origin, "origin", ""), (self.who, "who", "")):
            e.blockSignals(True)
            e.setText(g(key, d, str))
            e.blockSignals(False)
        if not self.folder.text():
            self.folder.setText(os.path.join(os.path.expanduser("~"), "Music", f"{paths.APP_NAME} exports"))
        self._loading = False
        self._enable()
        self._example()

    def _save(self):
        if getattr(self, "_loading", False):
            return
        s = self.qs
        for box, key in ((self.fmt, "fmt"), (self.rate, "rate"), (self.bits, "bits"), (self.dither, "dither"), (self.loud, "loudness"), (self.profile, "profile"), (self.quality, "quality")):
            s.setValue("music/export_" + key, box.currentData())
        for c, key in ((self.c_eq, "eq"), (self.c_fx, "fx"), (self.c_aids, "aids"), (self.c_limit, "limit"), (self.c_album, "album"), (self.c_tags, "tags"),
                       (self.c_bwf, "bwf"), (self.c_cues, "cues"), (self.c_replace, "replace")):
            s.setValue("music/export_" + key, c.isChecked())
        s.setValue("music/export_target", self.target.value())
        s.setValue("music/export_ceiling", self.ceiling.value())
        for e, key in ((self.pattern, "pattern"), (self.folder, "folder"), (self.desc, "desc"), (self.origin, "origin"), (self.who, "who")):
            s.setValue("music/export_" + key, e.text())

    def _fill_quality(self):
        fmt = self.fmt.currentData()
        self.quality.clear()
        for v, t in dv.QUALITY.get(fmt, ()):
            self.quality.addItem(t, v)

    def _enable(self):
        fmt = self.fmt.currentData()
        if self.quality.count() != len(dv.QUALITY.get(fmt, ())) or (self.quality.count() and self.quality.itemData(0) != dv.QUALITY[fmt][0][0]):
            self._fill_quality()
        lossy = fmt in dv.LOSSY
        self.bits.setEnabled(not lossy)
        self.dither.setEnabled(not lossy and self.bits.currentData() == 16)
        self.quality.setEnabled(lossy)
        self.rate.setEnabled(fmt != "opus")
        target = self.loud.currentData() == "target"
        for w in (self.target, self.ceiling, self.c_limit, self.c_album):
            w.setEnabled(target)
        wav = fmt == "wav"
        for w in (self.c_bwf, self.desc, self.origin, self.c_cues):
            w.setEnabled(wav)
        self.folder.setEnabled(not self.c_replace.isChecked())

    def _example(self):
        s = dv.Song("C:\\Music\\track.flac", title="Night Drive", artist="Nora Vale", album="Road Songs", track=3, year=2025, genre="Pop")
        self.example.setText("e.g. " + dv.name_for(s, self.pattern.text() or "{artist} - {title}") + dv.FORMATS[self.fmt.currentData()][0])

    def settings(self) -> dv.Settings:
        return dv.Settings(fmt=self.fmt.currentData(), rate=self.rate.currentData(), bits=self.bits.currentData(), dither=self.dither.currentData(),
                           quality=self.quality.currentData() or "", eq=self.c_eq.isChecked(), fx=self.c_fx.isChecked(), aids=self.c_aids.isChecked(),
                           loudness=self.loud.currentData(), target=self.target.value(), ceiling=self.ceiling.value(), limit=self.c_limit.isChecked(),
                           album=self.c_album.isChecked(), tags=self.c_tags.isChecked(), bwf=self.c_bwf.isChecked(), description=self.desc.text(),
                           originator=self.origin.text(), cues=self.c_cues.isChecked(), pattern=self.pattern.text() or "{artist} - {title}",
                           folder=self.folder.text(), replace=self.c_replace.isChecked())

    # ---------------------------------------------------------------- what's in the lists
    def song_of(self, path: str) -> dv.Song:
        r = self.lib.db.execute("SELECT id FROM songs WHERE path=? ORDER BY sub LIMIT 1", (path,)).fetchone()
        row = self.lib.rows([r[0]]).get(r[0]) if r else None
        notes = [(at, text, till) for _id, at, till, text in self.lib.notes(path)]
        if row is None:
            return dv.Song(path, notes=notes)
        return dv.Song(path, title=row.title or "", artist=row.artist or "", album=getattr(row, "album", "") or "", track=row.track, disc=row.disc,
                       year=row.year, genre=row.genre or "", begin=row.begin or 0.0, finish=row.finish or 0.0, sub=row.sub or 0,
                       gain=self.player.gain(row), notes=notes)

    def add(self, paths_: list[str], to_check: bool = False):
        lst = self.files if to_check else self.songs
        have = {lst.item(i).data(Qt.UserRole) for i in range(lst.count())}
        for p in paths_:
            if p not in have:
                it = QListWidgetItem(os.path.basename(p))
                it.setToolTip(p)
                it.setData(Qt.UserRole, p)
                lst.addItem(it)
        self.tabs.setCurrentIndex(1 if to_check else 0)

    def _add_files(self, lst):
        got, _ = QFileDialog.getOpenFileNames(self, "Files", os.path.expanduser("~"), AUDIO)
        if got:
            self.add(got, lst is self.files)

    def _add_folder(self, lst):
        d = QFileDialog.getExistingDirectory(self, "A folder", os.path.expanduser("~"))
        if d:
            found = []
            for root, _dirs, files in os.walk(d):
                found += [os.path.join(root, f) for f in sorted(files) if paths.is_music_file(f)]
            self.add(found, True)

    def _choose_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Where the files go", self.folder.text() or os.path.expanduser("~"))
        if d:
            self.folder.setText(os.path.normpath(d))

    # ---------------------------------------------------------------- working
    def _busy_on(self, on: bool):
        self._busy, self._cancel = on, False
        self.bar.setVisible(on)
        self.btn_stop.setVisible(on)
        self.btn_export.setEnabled(not on)
        self.btn_check.setEnabled(not on)

    def start_export(self):
        if self._busy:
            return
        paths_ = [self.songs.item(i).data(Qt.UserRole) for i in range(self.songs.count())]
        if not paths_:
            self.status.setText("Add songs first: right-click them in the library and choose Export, or Add files.")
            return
        st = self.settings()
        songs = [self.song_of(p) for p in paths_]
        configure = lambda e, song=None, st=st: self.player.configure(e, st.eq, st.fx, st.aids, song)
        self._busy_on(True)
        self.out_list.clear()

        def work():
            try:
                res = dv.export(songs, configure, st, lambda i, n, t: self._progress.emit(i, n, t), lambda: self._cancel)
                self._done.emit(("export", res), "")
            except Exception as e:
                self._done.emit(("export", []), str(e))
        threading.Thread(target=work, daemon=True).start()

    def start_check(self):
        if self._busy:
            return
        paths_ = [self.files.item(i).data(Qt.UserRole) for i in range(self.files.count())]
        if not paths_:
            self.status.setText("Add files or a folder to check.")
            return
        profile = self.profile.currentData()
        self._busy_on(True)
        self.table.setRowCount(0)

        def work():
            out = []
            try:
                for i, p in enumerate(paths_):
                    if self._cancel:
                        break
                    self._progress.emit(i, len(paths_), f"Checking {os.path.basename(p)}")
                    out.append(dv.check_file(p, profile, lambda: self._cancel))
                self._done.emit(("check", out), "")
            except InterruptedError:
                self._done.emit(("check", out), "stopped")
            except Exception as e:
                self._done.emit(("check", out), str(e))
        threading.Thread(target=work, daemon=True).start()

    def _on_progress(self, i: int, n: int, text: str):
        self.bar.setRange(0, max(1, n))
        self.bar.setValue(i)
        self.status.setText(text)

    def _on_done(self, what, error: str):
        kind, items = what
        self._busy_on(False)
        if kind == "export":
            self.results = items
            ok = 0
            for r in items:
                it = QListWidgetItem(f"✓ {r.path}" + (f"  ({r.lufs:.1f} LUFS, {r.tp:+.1f} dBTP)" if r.lufs > -150 and r.path else "")
                                     + (f" — {r.note}" if r.note else "") if r.path else f"✗ {os.path.basename(r.song.path)}: {r.error}")
                it.setData(Qt.UserRole, r.path)
                if r.backup:
                    it.setToolTip(f"The original was kept as {r.backup}")
                self.out_list.addItem(it)
                ok += bool(r.path)
            self.status.setText(error or f"{ok} of {len(items)} exported. Double-click one to see it in its folder.")
        else:
            self.reports = items
            self.table.setRowCount(len(items))
            for i, r in enumerate(items):
                vals = [os.path.basename(r.path), r.verdict, f"{r.lufs:.1f}" if r.lufs > -150 else "", f"{r.lra:.1f}" if r.lufs > -150 else "",
                        f"{r.tp:+.1f}" if r.tp > -150 else "", "; ".join(t for _, t in r.findings) or (r.error or "—")]
                for c, v in enumerate(vals):
                    cell = QTableWidgetItem(v)
                    if c == 0:
                        cell.setToolTip(r.path)
                    if c == 1:
                        cell.setForeground(QColor({"Passes": theme.pick("#4cd17a", theme.GOOD), "Notes": theme.pick("#ffb547", theme.WARN), "Fails": theme.pick("#ff5a4c", theme.BAD)}.get(r.verdict, theme.pick("#aaaaaa", theme.TEXT_DIM))))
                    if c == 5:
                        cell.setToolTip("\n".join(t for _, t in r.findings))
                    self.table.setItem(i, c, cell)
            self.table.resizeColumnsToContents()
            n = len(items)
            self.status.setText(error or f"{n} checked: {sum(r.verdict == 'Passes' for r in items)} pass, {sum(r.verdict == 'Notes' for r in items)} with notes, "
                                         f"{sum(r.verdict == 'Fails' for r in items)} fail.")

    def save_report(self, kind: str, path: str = ""):
        if not self.reports:
            self.status.setText("Check some files first.")
            return
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, "The report", os.path.join(os.path.expanduser("~/Documents"), f"{paths.APP_NAME} report.{kind}"),
                                                  "CSV (*.csv)" if kind == "csv" else "PDF (*.pdf)")
        if not path:
            return
        profile, who = self.profile.currentData(), self.who.text()
        if kind == "csv":
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                f.write(dv.report_csv(self.reports, profile, who))
        else:
            from PySide6.QtGui import QPageSize, QPdfWriter, QTextDocument
            w = QPdfWriter(path)
            w.setPageSize(QPageSize(QPageSize.A4))
            w.setResolution(120)
            doc = QTextDocument()
            doc.setHtml(dv.report_html(self.reports, profile, who))
            doc.print_(w)
        self.status.setText(f"Saved: {path}")

    def closeEvent(self, e):
        if self._busy and not self.quitting:
            self._cancel = True
        e.accept()
