"""Look up online, from the tag editor: which release on MusicBrainz the chosen songs are, which file is which track, and the cover from
the Cover Art Archive. Asked each time; says what it sends. What it finds goes into the editor, to be saved there (or not)."""
from __future__ import annotations

import os
import threading

from PySide6.QtCore import QByteArray, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from .. import access, paths, theme
from . import online
from .ui import clock, count

SENDS = ("Sends the album's name and artist to musicbrainz.org, and asks coverartarchive.org for the cover. Lyrelight names itself "
         "(Lyrelight, its version, its project's page); nothing about you is sent.")


def _table(headers, name) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setAccessibleName(name)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.verticalHeader().hide()
    t.verticalHeader().setDefaultSectionSize(24)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    t.horizontalHeader().setStretchLastSection(True)
    return t


class LookupDialog(QDialog):
    _found = Signal(int, object)        # token, [Release] or an error
    _got = Signal(int, object)          # token, Release or an error
    _cover = Signal(int, object)        # token, bytes or None

    def __init__(self, editor, entries):
        super().__init__(editor)
        self.ed, self.entries = editor, entries
        self.setWindowTitle(f"Look up online — {paths.APP_NAME}")
        self.resize(980, 720)
        self.net = online.Online(str(paths.data_dir() / "online-cache.db"))
        self.key = str(editor.qs.value("online/acoustid_key", "") or "").strip()
        self.releases: list[online.Release] = []
        self.rel: online.Release | None = None
        self.pairs: list = []
        self.cover_data: bytes | None = None
        self._token = 0
        l = QVBoxLayout(self)
        note = QLabel(SENDS + (" Recognise by sound sends the first song's fingerprint and length to acoustid.org, with your key."
                               if self.key else ""))
        note.setWordWrap(True)
        note.setProperty("dim", True)
        l.addWidget(note)
        row = QHBoxLayout()
        album = self._common("album")
        artist = self._common("albumartist") or self._common("artist")
        self.q_album, self.q_artist = QLineEdit(album), QLineEdit(artist)
        self.q_album.setAccessibleName("Album")
        self.q_artist.setAccessibleName("Artist")
        self.q_album.returnPressed.connect(self.search)
        self.q_artist.returnPressed.connect(self.search)
        self.b_search = QPushButton("Search")
        self.b_search.setDefault(True)
        self.b_search.clicked.connect(self.search)
        row.addWidget(QLabel("Album"))
        row.addWidget(self.q_album, 2)
        row.addWidget(QLabel("Artist"))
        row.addWidget(self.q_artist, 1)
        row.addWidget(self.b_search)
        if self.key:
            self.b_sound = QPushButton("Recognise by sound")
            self.b_sound.setToolTip("Sends a fingerprint of the first chosen song's sound to acoustid.org, with your key")
            self.b_sound.clicked.connect(self.recognise)
            row.addWidget(self.b_sound)
        l.addLayout(row)
        self.results = _table(["Title", "Artist", "Year", "Country", "Songs", "Format", "Label"], "Releases found")
        for i, w in enumerate((240, 190, 50, 60, 50, 110)):
            self.results.setColumnWidth(i, w)
        self.results.itemSelectionChanged.connect(self._chosen)
        l.addWidget(self.results, 2)
        mid = QHBoxLayout()
        self.matches = _table(["File", "Becomes", "Disc", "Track", "Length", "Sure"], "Which file is which track")
        for i, w in enumerate((260, 250, 40, 45, 60)):
            self.matches.setColumnWidth(i, w)
        mid.addWidget(self.matches, 1)
        self.cover = QLabel("")
        self.cover.setFixedSize(150, 150)
        self.cover.setAlignment(Qt.AlignCenter)
        self.cover.setWordWrap(True)
        self.cover.setProperty("dim", True)
        mid.addWidget(self.cover, 0, Qt.AlignTop)
        l.addLayout(mid, 3)
        self.c_names = QCheckBox("Titles, artists, album, numbers and year")
        self.c_people = QCheckBox("Composer, work, conductor and performers")
        self.c_ids = QCheckBox("MusicBrainz ids (other programs find the release by them)")
        self.c_cover = QCheckBox("The cover, from the Cover Art Archive")
        for c in (self.c_names, self.c_people, self.c_ids, self.c_cover):
            c.setChecked(True)
            l.addWidget(c)
        self.c_cover.toggled.connect(lambda on: on and self.rel is not None and self._fetch_cover())
        bottom = QHBoxLayout()
        self.status = QLabel("")
        self.status.setProperty("dim", True)
        self.status.setWordWrap(True)
        self.b_use = QPushButton("Use these")
        self.b_use.setProperty("accent", True)
        self.b_use.setEnabled(False)
        self.b_use.setToolTip("Puts them in the editor; Save there writes them")
        self.b_use.clicked.connect(self.use)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        bottom.addWidget(self.status, 1)
        bottom.addWidget(self.b_use)
        bottom.addWidget(close)
        l.addLayout(bottom)
        self._found.connect(self._on_found)
        self._got.connect(self._on_got)
        self._cover.connect(self._on_cover)
        access.make_keyboard(self)

    def _common(self, k: str) -> str:
        vals = {str(e.now(k) or "").strip() for e in self.entries} - {""}
        return vals.pop() if len(vals) == 1 else ""

    def _run(self, job, signal):
        self._token += 1
        token = self._token

        def work():
            try:
                got = job()
            except online.OnlineError as e:
                got = e
            except Exception as e:        # whatever it was, said in the window
                got = online.OnlineError(f"Something went wrong: {e}")
            try:
                signal.emit(token, got)
            except RuntimeError:          # the window is gone
                pass
        threading.Thread(target=work, daemon=True).start()
        return token

    # ---------------------------------------------------------------- finding
    def search(self):
        album, artist = self.q_album.text(), self.q_artist.text()
        n = len(self.entries)
        self.status.setText("Asking MusicBrainz…")
        self.b_search.setEnabled(False)
        self._run(lambda: self.net.search(album, artist, n if n > 1 else 0) or (self.net.search(album, artist) if n > 1 else []), self._found)

    def recognise(self):
        e = self.entries[0]
        ff = str(paths.ffmpeg_exe())
        self.status.setText(f"Listening to {os.path.basename(e.path)}, then asking AcoustID…")

        def job():
            hits = self.net.recognise(self.key, e.path, ff)
            ids = list(dict.fromkeys(r for _s, _rec, rels in hits[:3] for r in rels))[:8]
            out = []
            for rid in ids:
                try:
                    out.append(self.net.release(rid))
                except online.OnlineError:
                    continue
            if not out:
                raise online.OnlineError("AcoustID doesn't know this sound")
            return out
        self._run(job, self._found)

    def _on_found(self, token, got):
        if token != self._token:
            return
        self.b_search.setEnabled(True)
        if isinstance(got, Exception):
            self.status.setText(str(got))
            return
        self.releases = got
        t = self.results
        t.setRowCount(len(got))
        for i, r in enumerate(got):
            for c, v in enumerate((r.title, r.artist, r.year, r.country, str(r.tracks or ""), r.formats, r.label)):
                it = QTableWidgetItem(v)
                if c == 4 and r.tracks and r.tracks != len(self.entries):
                    it.setForeground(QColor(theme.TEXT_DIM))
                t.setItem(i, c, it)
        self.status.setText(f"{count(len(got), 'release')} found. Choose the one these songs are." if got else
                            "MusicBrainz knows no release by that name. Try fewer words, or without the artist.")
        if got:
            t.selectRow(0)

    def _chosen(self):
        rows = {i.row() for i in self.results.selectedIndexes()}
        if not rows:
            return
        r = self.releases[min(rows)]
        self.rel, self.pairs, self.cover_data = None, [], None
        self.b_use.setEnabled(False)
        self.matches.setRowCount(0)
        self.cover.setPixmap(QPixmap())
        self.cover.setText("")
        self.status.setText(f"Reading {r.title} from MusicBrainz…")
        rid = r.id
        self._run(lambda: r if r.media else self.net.release(rid), self._got)

    def _on_got(self, token, got):
        if token != self._token:
            return
        if isinstance(got, Exception):
            self.status.setText(str(got))
            return
        self.rel = got
        files = [(e.path, {k: e.now(k) for k in ("title", "track", "disc")}, self._length(e)) for e in self.entries]
        self.pairs = [(self.entries[i], t, sure) for i, t, sure in online.match(files, got)]
        m = self.matches
        m.setRowCount(len(self.pairs))
        for k, (e, t, sure) in enumerate(self.pairs):
            vals = (os.path.basename(e.path), t.title if t else "— no track fits —", str(t.disc) if t else "", str(t.number) if t else "",
                    clock(t.length) if t and t.length else "", f"{sure:.0%}" if t else "")
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if t is None or sure < .6:
                    it.setForeground(QColor(theme.pick("#ffb547", theme.WARN)))
                m.setItem(k, c, it)
        fit = sum(t is not None for _, t, _ in self.pairs)
        self.status.setText(f"{got.title} ({got.year or 'no year'}): {fit} of {len(self.pairs)} songs fit a track."
                            + ("" if fit == len(self.pairs) else " Those that don't are left as they are."))
        self.b_use.setEnabled(fit > 0)
        if got.cover and self.c_cover.isChecked():
            self._fetch_cover()
        elif not got.cover:
            self.cover.setText("The Cover Art Archive has no cover for it")

    def _length(self, e) -> float:
        r = self.ed.lib.by_path(e.path)
        return float(r.duration or 0) if r is not None else 0.0

    def _fetch_cover(self):
        if self.rel is None or not self.rel.cover:
            return
        self.cover.setText("Getting the cover…")
        rid = self.rel.id
        token = self._token

        def work():
            try:
                data = self.net.cover(rid)
            except online.OnlineError:
                data = None
            try:
                self._cover.emit(token, data)
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _on_cover(self, token, data):
        if token != self._token:
            return
        img = QImage()
        if data and img.loadFromData(QByteArray(data)):
            self.cover_data = data
            self.cover.setPixmap(QPixmap.fromImage(img).scaled(146, 146, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            self.cover_data = None
            self.cover.setText("No cover came")

    # ---------------------------------------------------------------- into the editor
    def use(self):
        if self.rel is None:
            return
        what = {k for k, c in (("names", self.c_names), ("people", self.c_people), ("ids", self.c_ids)) if c.isChecked()}
        n = 0
        for e, t, _sure in self.pairs:
            if t is None:
                continue
            fields = online.tags_for(self.rel, t, what)
            if self.c_cover.isChecked() and self.cover_data:
                fields["cover"] = self.cover_data
            self.ed.put(e, fields)
            n += 1
        self.ed._after_tool(f"Filled in from MusicBrainz for {count(n, 'song')}. Save to write them.")
        self.accept()

    def done(self, r):
        self._token += 1
        try:
            self.net.close()
        except Exception:
            pass
        super().done(r)
