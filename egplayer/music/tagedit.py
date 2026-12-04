"""The tag editor: one song or thousands at once. Fields typed in, tags from the file names and names from the tags, find and replace,
tracks numbered. Nothing is written until Save; then each file is written safely (tagwrite) and every change can be undone, also after
a restart, from the History tab."""
from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass, field

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QItemSelection, QItemSelectionModel, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame, QGridLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QScrollArea, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QToolButton, QVBoxLayout, QWidget)

from .. import access, paths, theme
from . import tags as tagread
from . import tagwrite as tw
from .ui import count, font

COLUMNS = (("file", "File"), ("title", "Title"), ("artist", "Artist"), ("album", "Album"), ("albumartist", "Album artist"), ("track", "Track"),
           ("disc", "Disc"), ("year", "Year"), ("genre", "Genre"), ("composer", "Composer"))
GROUPS = (("", (("title", "Title"), ("artist", "Artist"), ("album", "Album"), ("albumartist", "Album artist"), (("track", "tracks"), "Track"),
                (("disc", "discs"), "Disc"), ("year", "Year"), ("genre", "Genre"))),
          ("Who made it", (("composer", "Composer"), ("lyricist", "Lyricist"), ("conductor", "Conductor"), ("performers", "Performers"))),
          ("Classical", (("work", "Work"), ("movement", "Movement"), (("movement_no", "movements"), "Movement number"))),
          ("More", (("comment", "Comment"), ("lyrics", "Lyrics"), ("bpm", "BPM"), ("key", "Key"), ("compilation", "Compilation"))),
          ("MusicBrainz", (("mb_track", "Recording"), ("mb_album", "Release"), ("mb_releasegroup", "Release group"), ("mb_artist", "Artist"),
                           ("mb_albumartist", "Album artist"))))
LONG = ("lyrics", "performers")
TEXT = tuple(k for k in tw.FIELDS if k not in ("cover", "compilation"))
TOKENS = ("title", "artist", "album", "albumartist", "track", "tracks", "disc", "discs", "year", "genre", "composer", "work", "movement",
          "conductor", "ignore")
NUMBERS = ("track", "tracks", "disc", "discs", "year", "movement_no", "movements")
MIXED = "(different in each)"
IMAGES = "Pictures (*.jpg *.jpeg *.png *.webp *.gif *.bmp)"
BIGGEST = 16 << 20


@dataclass
class Entry:
    path: str
    values: dict = field(default_factory=dict)      # as the file has them; the cover as a token
    pending: dict = field(default_factory=dict)     # what Save will write; the cover as bytes
    rename: str = ""                                # a new name, for Save
    error: str = ""                                 # why it can't be edited, or why it wasn't saved
    readable: bool = True
    items: list = field(default_factory=list)

    def now(self, k: str):
        if k in self.pending:
            v = self.pending[k]
            return tw.cover_token(v) if k == "cover" else v
        return self.values.get(k, "")

    def changed(self) -> bool:
        return bool(self.pending or self.rename)


# ---------------------------------------------------------------------- patterns
def from_name(pattern: str, path: str) -> dict | None:
    """%artist% - %title% read out of the file's name. A \\ in the pattern reaches into the folders above: %artist%\\%album%\\%track% %title%"""
    want = [p for p in pattern.replace("/", "\\").split("\\") if p]
    have = os.path.splitext(path)[0].replace("/", "\\").split("\\")
    if not want or len(have) < len(want):
        return None
    text = "\\".join(have[-len(want):])
    rx, names = "", []
    for piece in re.split(r"(%\w+%)", "\\".join(want)):
        m = re.fullmatch(r"%(\w+)%", piece)
        if m and m.group(1).lower() in TOKENS:
            k = m.group(1).lower()
            rx += rf"(?P<g{len(names)}>\d+)" if k in NUMBERS else rf"(?P<g{len(names)}>[^\\]+?)"
            names.append(k)
        else:
            rx += re.escape(piece)
    m = re.fullmatch(rx, text, re.I)
    if not m:
        return None
    out = {}
    for i, k in enumerate(names):
        v = " ".join(m.group(f"g{i}").replace("_", " ").split())
        if k != "ignore" and v:
            out[k] = str(int(v)) if k in NUMBERS and v.isdigit() else v
    return out


def to_name(pattern: str, e: Entry) -> str:
    """The file's new name from its tags, with its ending; '' if nothing would be left of it"""
    def val(m):
        k = m.group(1).lower()
        if k not in TOKENS or k == "ignore":
            return m.group(0)
        v = str(e.now(k) or "").strip()
        if k == "track" and v.isdigit():
            v = v.zfill(max(2, len(str(e.now("tracks") or ""))))
        return v
    name = re.sub(r"%(\w+)%", val, pattern)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = " ".join(name.split()).strip(" .")[:180].strip(" .")
    if not name or not re.search(r"\w", name):
        return ""
    return name + os.path.splitext(e.path)[1]


def replaced(text: str, find: str, repl: str, case: bool, regex: bool) -> str:
    if not find:
        return text
    flags = 0 if case else re.I
    if regex:
        return re.sub(find, repl, text, flags=flags)
    return re.sub(re.escape(find), lambda _m: repl, text, flags=flags)


def picture_bytes(img: QImage) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


# ---------------------------------------------------------------------- the window
class TagEditor(QWidget):
    _read = Signal(int, object)              # token, [(path, values, error)]
    _progress = Signal(int, int, str)
    _done = Signal(str, object, object)      # "save" | "undo", Result, {path: Song} read again for the library
    _back = Signal()                         # the files the player had open are written: it can go on

    def __init__(self, page):
        super().__init__(None, Qt.Window)
        self.page, self.qs, self.lib = page, page.qs, page.lib
        self.setWindowTitle(f"Edit tags — {paths.APP_NAME}")
        self.resize(1240, 780)
        self.quitting = False
        self.history = tw.History(str(paths.data_dir() / "tag-history.db"))
        try:
            self.history.recover()
        except Exception:
            pass
        self._close_after = False
        self.entries: list[Entry] = []
        self._token = 0
        self._busy = False
        self._cancel = False
        self._loading = False
        self._dirty: set[int] = set()
        self._cover_bytes: bytes | None = None
        self._rows_soon = QTimer(self, singleShot=True, interval=120, timeout=self._refresh_dirty)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        self.count = QLabel("")
        self.count.setProperty("dim", True)
        add = QPushButton("Add files…")
        add.clicked.connect(self._add_files)
        take = QPushButton("Take off the list")
        take.setToolTip("Takes the chosen files off this list; nothing happens to them (Delete)")
        take.clicked.connect(self._take_off)
        self.b_online = QPushButton("Look up online…")
        self.b_online.setToolTip("Which release on MusicBrainz the chosen songs are; covers from the Cover Art Archive. Asks first; "
                                 "switched on in Settings, Music, Online.")
        self.b_online.clicked.connect(self.look_up)
        top.addWidget(self.count, 1)
        top.addWidget(self.b_online)
        top.addWidget(add)
        top.addWidget(take)
        ll.addLayout(top)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels([t for _, t in COLUMNS])
        self.table.setAccessibleName("Files")
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.setWordWrap(False)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.Interactive)
        h.setStretchLastSection(True)
        for i, w in enumerate((230, 200, 150, 170, 130, 50, 42, 50, 90, 120)):
            self.table.setColumnWidth(i, w)
        self.table.itemSelectionChanged.connect(self._on_selection)
        delete = QShortcut(QKeySequence(QKeySequence.Delete), self.table)
        delete.setContext(Qt.WidgetShortcut)
        delete.activated.connect(self._take_off)
        ll.addWidget(self.table, 3)
        self.tools = QTabWidget()
        self.tools.addTab(self._from_names_tab(), "Tags from file names")
        self.tools.addTab(self._names_tab(), "File names from tags")
        self.tools.addTab(self._replace_tab(), "Find and replace")
        self.tools.addTab(self._number_tab(), "Number")
        self.tools.addTab(self._history_tab(), "History")
        self.tools.currentChanged.connect(lambda i: i == 4 and self._fill_history())
        ll.addWidget(self.tools, 0)
        split.addWidget(left)
        split.addWidget(self._form())
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([760, 460])
        lay.addWidget(split, 1)

        row = QHBoxLayout()
        self.status = QLabel("")
        self.status.setProperty("dim", True)
        self.status.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setMaximumHeight(8)
        self.bar.setMaximumWidth(260)
        self.bar.hide()
        self.btn_stop = QPushButton("Stop")
        self.btn_stop.hide()
        self.btn_stop.clicked.connect(lambda: setattr(self, "_cancel", True))
        self.btn_discard = QPushButton("Discard changes")
        self.btn_discard.clicked.connect(self.discard)
        self.btn_save = QPushButton("Save")
        self.btn_save.setProperty("accent", True)
        self.btn_save.setToolTip("Writes the changes into the files (Ctrl+S). Each can be undone from the History tab, also later.")
        self.btn_save.clicked.connect(self.save)
        row.addWidget(self.status, 1)
        row.addWidget(self.bar)
        row.addWidget(self.btn_stop)
        row.addWidget(self.btn_discard)
        row.addWidget(self.btn_save)
        lay.addLayout(row)
        QShortcut(QKeySequence(QKeySequence.Save), self).activated.connect(self.save)
        self._read.connect(self._on_read)
        self._back.connect(self._take_back)
        self._held = None
        self._progress.connect(self._on_progress)
        self._done.connect(self._on_done)
        self._forget_old()
        self._update()
        access.make_keyboard(self)

    # ---------------------------------------------------------------- building
    def _form(self) -> QWidget:
        box = QWidget()
        g = QVBoxLayout(box)
        g.setContentsMargins(8, 0, 4, 0)
        g.setSpacing(6)
        cov = QHBoxLayout()
        self.cover = QLabel()
        self.cover.setFixedSize(132, 132)
        self.cover.setAlignment(Qt.AlignCenter)
        self.cover.setFrameShape(QFrame.StyledPanel)
        self.cover.setProperty("dim", True)
        self.cover.setWordWrap(True)
        self.cover.setAccessibleName("Cover")
        side = QVBoxLayout()
        self.cover_note = QLabel("")
        self.cover_note.setProperty("dim", True)
        self.cover_note.setWordWrap(True)
        b_choose, b_paste, b_remove, self.b_cover_keep = QPushButton("Choose…"), QPushButton("Paste"), QPushButton("Remove"), QPushButton("Keep as it was")
        b_choose.clicked.connect(self._choose_cover)
        b_paste.clicked.connect(self._paste_cover)
        b_remove.clicked.connect(lambda: self._set_cover(b""))
        self.b_cover_keep.clicked.connect(lambda: self._keep("cover"))
        self.cover_buttons = (b_choose, b_paste, b_remove)
        side.addWidget(QLabel("Cover"))
        side.addWidget(self.cover_note)
        for b in (b_choose, b_paste, b_remove, self.b_cover_keep):
            b.setMaximumWidth(170)
            side.addWidget(b)
        side.addStretch(1)
        cov.addWidget(self.cover)
        cov.addLayout(side, 1)
        g.addLayout(cov)
        self.fields: dict[str, QWidget] = {}
        self.labels: dict[str, tuple[QLabel, QToolButton]] = {}
        inner = QWidget()
        il = QVBoxLayout(inner)
        il.setContentsMargins(0, 0, 6, 0)
        f = QFormLayout()           # one for all, so the names line up
        f.setLabelAlignment(Qt.AlignRight)
        f.setHorizontalSpacing(8)
        f.setVerticalSpacing(5)
        f.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        for title, items in GROUPS:
            if title:
                t = QLabel(title)
                t.setFont(font(12, QFont.DemiBold))
                t.setContentsMargins(0, 8, 0, 0)
                f.addRow(t)
            for key, label in items:
                keys = key if isinstance(key, tuple) else (key,)
                lab = QLabel(label)
                reset = QToolButton()
                reset.setText("↺")
                reset.setToolTip(f"{label}: keep as it was")
                reset.setAccessibleName(f"{label}: keep as it was")
                reset.setAutoRaise(True)
                reset.setVisible(False)
                reset.clicked.connect(lambda _=False, ks=keys: [self._keep(k) for k in ks])
                line = QHBoxLayout()
                line.setSpacing(4)
                for n, k in enumerate(keys):
                    if n:
                        line.addWidget(QLabel("of"))
                    w = self._field(k, label if not n else f"{label}: of")
                    line.addWidget(w, 1 if len(keys) == 1 else 0)
                    self.labels[k] = (lab, reset)
                if len(keys) > 1:
                    line.addStretch(1)
                line.addWidget(reset)
                f.addRow(lab, line)
        il.addLayout(f)
        il.addStretch(1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setWidget(inner)
        g.addWidget(area, 1)
        return box

    def _field(self, k: str, name: str) -> QWidget:
        if k in LONG:
            w = QPlainTextEdit()
            w.setTabChangesFocus(True)
            w.setFixedHeight(64 if k == "performers" else 96)
            w.textChanged.connect(lambda k=k, w=w: not self._loading and self._edit(k, w.toPlainText()))
            if k == "performers":
                w.setPlaceholderText("One a line: Name (instrument)")
        elif k == "compilation":
            w = QCheckBox("Songs by various artists")
            w.clicked.connect(lambda on, k=k: self._edit(k, "1" if on else ""))
        else:
            w = QLineEdit()
            w.textEdited.connect(lambda text, k=k: self._edit(k, text))
            if k in NUMBERS or k == "bpm":
                w.setFixedWidth(64)
        w.setAccessibleName(name)
        self.fields[k] = w
        return w

    def _tab(self) -> tuple[QWidget, QVBoxLayout]:
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(8, 8, 8, 8)
        l.setSpacing(6)
        return w, l

    def _note(self, l, text: str) -> QLabel:
        n = QLabel(text)
        n.setProperty("dim", True)
        n.setWordWrap(True)
        l.addWidget(n)
        return n

    def _from_names_tab(self) -> QWidget:
        w, l = self._tab()
        row = QHBoxLayout()
        self.from_pat = QLineEdit(self.qs.value("tags/from_names", "%artist% - %title%", type=str))
        self.from_pat.setAccessibleName("Pattern for tags from file names")
        self.from_pat.textChanged.connect(self._preview_from)
        go = QPushButton("Fill in")
        go.clicked.connect(self.fill_from_names)
        row.addWidget(QLabel("Pattern"))
        row.addWidget(self.from_pat, 1)
        row.addWidget(go)
        l.addLayout(row)
        self._note(l, "%title% %artist% %album% %albumartist% %track% %disc% %year% %genre% %composer% %work% %ignore% — a \\ reaches into "
                      "the folders above, as in %artist%\\%album%\\%track% %title%")
        self.from_prev = self._note(l, "")
        return w

    def _names_tab(self) -> QWidget:
        w, l = self._tab()
        row = QHBoxLayout()
        self.name_pat = QLineEdit(self.qs.value("tags/names", "%track% - %title%", type=str))
        self.name_pat.setAccessibleName("Pattern for file names from tags")
        self.name_pat.textChanged.connect(self._preview_names)
        go = QPushButton("Rename")
        go.setToolTip("The new names are given on Save; the files stay in their folders")
        go.clicked.connect(self.names_from_tags)
        row.addWidget(QLabel("Pattern"))
        row.addWidget(self.name_pat, 1)
        row.addWidget(go)
        l.addLayout(row)
        self._note(l, "The same %names% as for tags; a track number gets a 0 in front where that keeps them in order. Lyrics beside a file "
                      "(.lrc) go with it.")
        self.name_prev = self._note(l, "")
        return w

    def _replace_tab(self) -> QWidget:
        w, l = self._tab()
        grid = QGridLayout()
        self.rep_in = QComboBox()
        self.rep_in.setAccessibleName("Find in")
        self.rep_in.addItem("Every text field", "")
        for k in TEXT:
            self.rep_in.addItem(tw.LABELS[k], k)
        self.rep_find, self.rep_with = QLineEdit(), QLineEdit()
        self.rep_find.setAccessibleName("Find")
        self.rep_with.setAccessibleName("Replace with")
        self.rep_case, self.rep_rx = QCheckBox("Match case"), QCheckBox("Regular expression")
        go = QPushButton("Replace")
        go.clicked.connect(self.find_replace)
        for x in (self.rep_find, self.rep_with):
            x.textChanged.connect(self._preview_replace)
        for x in (self.rep_case, self.rep_rx):
            x.toggled.connect(self._preview_replace)
        self.rep_in.currentIndexChanged.connect(self._preview_replace)
        grid.addWidget(QLabel("In"), 0, 0)
        grid.addWidget(self.rep_in, 0, 1)
        grid.addWidget(self.rep_case, 0, 2)
        grid.addWidget(self.rep_rx, 0, 3)
        grid.addWidget(QLabel("Find"), 1, 0)
        grid.addWidget(self.rep_find, 1, 1, 1, 3)
        grid.addWidget(QLabel("Replace with"), 2, 0)
        grid.addWidget(self.rep_with, 2, 1, 1, 2)
        grid.addWidget(go, 2, 3)
        grid.setColumnStretch(1, 1)
        l.addLayout(grid)
        self.rep_prev = self._note(l, "")
        return w

    def _number_tab(self) -> QWidget:
        w, l = self._tab()
        self.num_total = QCheckBox("Also say how many tracks there are")
        self.num_total.setChecked(True)
        self.num_disc = QCheckBox("Start again at 1 on each disc")
        self.num_disc.setChecked(True)
        go = QPushButton("Number them")
        go.clicked.connect(self.number)
        self._note(l, "The chosen songs get the track numbers 1, 2, 3… in the order of the list.")
        l.addWidget(self.num_total)
        l.addWidget(self.num_disc)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(go)
        l.addLayout(row)
        l.addStretch(1)
        return w

    def _history_tab(self) -> QWidget:
        w, l = self._tab()
        self.hist = QTableWidget(0, 4)
        self.hist.setHorizontalHeaderLabels(["When", "What", "Files", ""])
        self.hist.setAccessibleName("History of tag changes")
        self.hist.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.hist.setSelectionMode(QAbstractItemView.SingleSelection)
        self.hist.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.hist.verticalHeader().hide()
        self.hist.verticalHeader().setDefaultSectionSize(24)
        self.hist.horizontalHeader().setStretchLastSection(True)
        for i, x in enumerate((130, 330, 60)):
            self.hist.setColumnWidth(i, x)
        self.hist.setMaximumHeight(170)
        self.hist.itemSelectionChanged.connect(self._hist_enable)
        l.addWidget(self.hist)
        row = QHBoxLayout()
        self.hist_note = QLabel("")
        self.hist_note.setProperty("dim", True)
        self.btn_undo = QPushButton("Undo")
        self.btn_undo.clicked.connect(self.undo_chosen)
        show = QPushButton("Edit these files")
        show.setToolTip("Puts the files of this change on the list")
        show.clicked.connect(self._hist_files)
        row.addWidget(self.hist_note, 1)
        row.addWidget(show)
        row.addWidget(self.btn_undo)
        l.addLayout(row)
        return w

    # ---------------------------------------------------------------- the files
    def open(self, files: list[str]):
        """Puts these on the list and chooses them, and reads their tags. With nothing waiting to be saved, the list becomes these."""
        files = list(dict.fromkeys(os.path.normpath(p) for p in files))
        if files and not any(e.changed() for e in self.entries):
            keep = {os.path.normcase(p) for p in files}
            self.entries = [e for e in self.entries if os.path.normcase(e.path) in keep]
        have = {os.path.normcase(e.path) for e in self.entries}
        new = [p for p in files if os.path.normcase(p) not in have]
        self._want = {os.path.normcase(p) for p in files}
        if not new:
            self._fill_table()
            return
        self._token += 1
        token = self._token
        self.status.setText(f"Reading the tags of {count(len(new), 'file')}…")

        def work():
            out = []
            for p in new:
                if token != self._token:
                    return
                try:
                    out.append((p, tw.read(p, cover=False), ""))
                except tw.TagError as e:
                    out.append((p, {}, str(e)))
                except OSError as e:
                    out.append((p, {}, tw._why(e)))
            self._read.emit(token, out)
        threading.Thread(target=work, daemon=True).start()

    def _on_read(self, token: int, out):
        if token != self._token:
            return
        for p, values, err in out:
            self.entries.append(Entry(p, values, error=err, readable=not err))
        self.status.setText("")
        self._fill_table()

    def _fill_table(self):
        t = self.table
        t.blockSignals(True)
        t.setRowCount(len(self.entries))
        for i, e in enumerate(self.entries):
            e.items = []
            for c in range(len(COLUMNS)):
                it = QTableWidgetItem("")
                it.setData(Qt.UserRole, i)
                t.setItem(i, c, it)
                e.items.append(it)
            self._show_row(e)
        want = getattr(self, "_want", set())
        rows = [i for i, e in enumerate(self.entries) if os.path.normcase(e.path) in want] or list(range(len(self.entries)))
        pick = QItemSelection()
        for i in rows:
            pick.select(t.model().index(i, 0), t.model().index(i, len(COLUMNS) - 1))
        t.selectionModel().select(pick, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
        if rows:
            t.scrollToItem(t.item(rows[0], 0))
        t.blockSignals(False)
        self._on_selection()

    def _show_row(self, e: Entry):
        bold = QFont(self.table.font())
        bold.setBold(True)
        for c, (k, _) in enumerate(COLUMNS):
            it = e.items[c]
            if k == "file":
                name = os.path.basename(e.path)
                it.setText(e.rename or name)
                tip = e.path + (f"\nNew name: {e.rename}" if e.rename else "") + (f"\n{e.error}" if e.error else "")
                it.setToolTip(tip)
                hot = bool(e.rename)
            else:
                v = e.now(k)
                if k == "track" and e.now("tracks"):
                    v = f"{v}/{e.now('tracks')}"
                elif k == "disc" and e.now("discs"):
                    v = f"{v}/{e.now('discs')}"
                it.setText(str(v).replace("\n", " ⏎ "))
                hot = k in e.pending or (k == "track" and "tracks" in e.pending) or (k == "disc" and "discs" in e.pending)
                it.setToolTip(f"Was: {e.values.get(k, '')}" if hot else "")
            it.setFont(bold if hot else self.table.font())
            it.setForeground(QColor(theme.pick("#ff5a4c", theme.BAD)) if e.error and k == "file" else QColor(theme.ACCENT_TEXT) if hot else
                             QColor(theme.TEXT_DIM) if not e.readable else QColor(theme.TEXT))

    def chosen(self) -> list[Entry]:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [self.entries[r] for r in rows if 0 <= r < len(self.entries) and self.entries[r].readable]

    def _add_files(self):
        exts = " ".join("*." + x for x in sorted(paths.MUSIC_EXTS))
        files, _ = QFileDialog.getOpenFileNames(self, "Files to edit", os.path.expanduser("~/Music"), f"Sound ({exts});;Everything (*)")
        if files:
            self.open([os.path.normpath(f) for f in files])

    def _take_off(self):
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        if not rows:
            return
        lose = [self.entries[r] for r in rows if self.entries[r].changed()]
        if lose and QMessageBox.question(self, "Take off the list", f"{count(len(lose), 'of them has', 'of them have')} changes not saved yet. "
                                         "Take them off anyway?") != QMessageBox.Yes:
            return
        gone = set(rows)
        self.entries = [e for i, e in enumerate(self.entries) if i not in gone]
        self._want = set()
        self._fill_table()

    # ---------------------------------------------------------------- the form
    def _on_selection(self):
        sel = self.chosen()
        self._loading = True
        for k, w in self.fields.items():
            have = [e for e in sel if k in e.values]
            w.setEnabled(bool(have))
            vals = {str(e.now(k) or "") for e in have}
            one = vals.pop() if len(vals) == 1 else ""
            mixed = len(vals) > 0
            if isinstance(w, QLineEdit):
                w.setText(one)
                w.setPlaceholderText(("(mixed)" if w.maximumWidth() < 200 else MIXED) if mixed else "")
                w.setToolTip("Different in each: what's typed here is put in all of them" if mixed else "")
            elif isinstance(w, QPlainTextEdit):
                w.setPlainText(one)
                w.setPlaceholderText(MIXED if mixed else ("One a line: Name (instrument)" if k == "performers" else ""))
            elif isinstance(w, QCheckBox):
                w.setTristate(mixed)
                w.setCheckState(Qt.PartiallyChecked if mixed else Qt.Checked if one not in ("", "0") else Qt.Unchecked)
        self._loading = False
        self._marks()
        self._show_cover()
        self._update()
        self._preview_from()
        self._preview_names()
        self._preview_replace()

    def _marks(self):
        sel = self.chosen()
        for k, (lab, reset) in self.labels.items():
            keys = [x for x, (l2, _) in self.labels.items() if l2 is lab]
            hot = any(x in e.pending for e in sel for x in keys)
            theme.styled(lab, lambda hot=hot: f"color: {theme.ACCENT_TEXT}; font-weight: 600;" if hot else "")
            reset.setVisible(hot)
        self.b_cover_keep.setVisible(any("cover" in e.pending for e in sel))

    def _edit(self, k: str, v: str):
        """What was typed, for every chosen file that can have it"""
        if self._loading:
            return
        v = v if k in LONG else v.strip()
        for e in self.chosen():
            if k not in e.values:
                continue
            if v == str(e.values.get(k) or "").strip():
                e.pending.pop(k, None)
            else:
                e.pending[k] = v
            self._dirty.add(id(e))
        if isinstance(self.fields.get(k), QCheckBox):
            self.fields[k].setTristate(False)
        self._rows_soon.start()
        self._marks()
        self._update()

    def put(self, e: Entry, fields: dict):
        """These values for this file, waiting to be saved; those it has already, or can't have, aren't"""
        for k, v in fields.items():
            if k not in e.values:
                continue
            if k == "cover":
                same = tw.cover_token(v) == e.values.get("cover", "")
            else:
                v = v if k in LONG else str(v or "").strip()
                same = v.strip() == str(e.values.get(k) or "").strip()
            if same:
                e.pending.pop(k, None)
            else:
                e.pending[k] = v
        self._dirty.add(id(e))

    def look_up(self):
        if not self.qs.value("online/mb_on", False, type=bool):
            QMessageBox.information(self, paths.APP_NAME, "Looking up online is off. It can be switched on in Settings, Music, Online: "
                                    "then the album's name and artist are sent to MusicBrainz when you ask here, and nothing else.")
            return
        sel = self.chosen()
        if not sel:
            self.status.setText("Choose the songs of one album first.")
            return
        from .lookup import LookupDialog
        LookupDialog(self, sel).open()

    def _keep(self, k: str):
        for e in self.chosen():
            if e.pending.pop(k, None) is not None:
                self._dirty.add(id(e))
        self._refresh_dirty()
        self._on_selection()

    def _refresh_dirty(self):
        for e in self.entries:
            if id(e) in self._dirty and e.items:
                self._show_row(e)
        self._dirty.clear()

    def _update(self):
        n, sel = len(self.entries), len(self.chosen())
        ch = sum(e.changed() for e in self.entries)
        self.count.setText(f"{count(n, 'file')} · {sel} chosen" + (f" · {count(ch, 'with changes', 'with changes')} not saved yet" if ch else ""))
        self.btn_save.setEnabled(bool(ch) and not self._busy)
        self.btn_discard.setEnabled(bool(ch) and not self._busy)
        bad = [e for e in self.entries if not e.readable]
        if bad and not self.status.text():
            self.status.setText(f"{count(len(bad), 'file')} can't be edited: {bad[0].error}")

    # ---------------------------------------------------------------- the cover
    def _show_cover(self):
        sel = [e for e in self.chosen() if "cover" in e.values]
        for b in self.cover_buttons:
            b.setEnabled(bool(sel))
        self.cover.setPixmap(QPixmap())
        if not sel:
            self.cover.setText("—")
            self.cover_note.setText("")
            return
        tokens = {e.now("cover") for e in sel}
        if len(tokens) > 1:
            self.cover.setText("Different in each")
            self.cover_note.setText("A picture chosen now is put in all of them.")
            return
        e = sel[0]
        data = e.pending.get("cover") if "cover" in e.pending else None
        if data is None and e.values.get("cover"):
            try:
                data = tw.read(e.path).get("cover") or b""
            except (tw.TagError, OSError):
                data = b""
        img = QImage()
        if data and img.loadFromData(QByteArray(data)):
            self.cover.setPixmap(QPixmap.fromImage(img).scaled(128, 128, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            self.cover_note.setText(f"{img.width()} × {img.height()}, {len(data) // 1024 or 1} KB")
        else:
            self.cover.setText("No cover")
            self.cover_note.setText("")

    def _set_cover(self, data: bytes):
        for e in self.chosen():
            self.put(e, {"cover": data})
        self._refresh_dirty()
        self._marks()
        self._show_cover()
        self._update()

    def _choose_cover(self):
        f, _ = QFileDialog.getOpenFileName(self, "A picture for the cover", os.path.expanduser("~/Pictures"), IMAGES)
        if not f:
            return
        try:
            if os.path.getsize(f) > BIGGEST:
                self.status.setText("That picture is too big for a cover (more than 16 MB).")
                return
            data = open(f, "rb").read()
        except OSError as e:
            self.status.setText(tw._why(e))
            return
        img = QImage()
        if not img.loadFromData(QByteArray(data)):
            self.status.setText("That isn't a picture Lyrelight can read.")
            return
        if data[:3] != b"\xff\xd8\xff" and data[:8] != b"\x89PNG\r\n\x1a\n":   # what every player can show
            data = picture_bytes(img)
        self._set_cover(data)

    def _paste_cover(self):
        md = QApplication.clipboard().mimeData()
        img = QImage()
        if md is not None and md.hasImage():
            img = QImage(md.imageData())
        elif md is not None and md.hasUrls():
            for u in md.urls():
                if u.isLocalFile() and img.load(u.toLocalFile()):
                    break
        if img.isNull():
            self.status.setText("There's no picture to paste: copy one first.")
            return
        self._set_cover(picture_bytes(img))

    # ---------------------------------------------------------------- tools
    def _preview_from(self):
        sel = self.chosen()
        if not sel:
            self.from_prev.setText("")
            return
        got = from_name(self.from_pat.text(), sel[0].path)
        fits = sum(from_name(self.from_pat.text(), e.path) is not None for e in sel[:2000])
        self.from_prev.setText((f"{os.path.basename(sel[0].path)} → " + ", ".join(f"{tw.LABELS.get(k, k)}: {v}" for k, v in got.items())
                                if got else f"{os.path.basename(sel[0].path)} doesn't fit the pattern.")
                               + (f"  ({fits} of {len(sel)} fit)" if len(sel) > 1 else ""))

    def fill_from_names(self):
        self.qs.setValue("tags/from_names", self.from_pat.text())
        n = 0
        for e in self.chosen():
            got = from_name(self.from_pat.text(), e.path)
            if got:
                self.put(e, got)
                n += 1
        self._after_tool(f"Filled in from the names of {count(n, 'file')}. Save to write them.")

    def _preview_names(self):
        sel = self.chosen()
        if not sel:
            self.name_prev.setText("")
            return
        new = to_name(self.name_pat.text(), sel[0])
        self.name_prev.setText(f"{os.path.basename(sel[0].path)} → {new}" if new else "Nothing would be left of the name.")

    def names_from_tags(self):
        self.qs.setValue("tags/names", self.name_pat.text())
        taken: dict[str, Entry] = {}
        for e in self.entries:
            name = e.rename or os.path.basename(e.path)
            taken[os.path.normcase(os.path.join(os.path.dirname(e.path), name))] = e
        n, clash = 0, 0
        for e in self.chosen():
            new = to_name(self.name_pat.text(), e)
            if not new:
                continue
            if new == os.path.basename(e.path):
                e.rename = ""
                continue
            full = os.path.normcase(os.path.join(os.path.dirname(e.path), new))
            other = taken.get(full)
            if (other is not None and other is not e) or (other is None and os.path.exists(full) and full != os.path.normcase(e.path)):
                clash += 1
                continue
            taken.pop(os.path.normcase(os.path.join(os.path.dirname(e.path), e.rename or os.path.basename(e.path))), None)
            taken[full] = e
            e.rename = new
            n += 1
            self._dirty.add(id(e))
        self._after_tool(f"{count(n, 'new name')}. Save to give them." + (f" {count(clash, 'file')} would get a name that's taken: left as "
                                                                             "they are." if clash else ""))

    def _replace_keys(self) -> list[str]:
        k = self.rep_in.currentData()
        return [k] if k else list(TEXT)

    def _replaced(self, e: Entry, k: str):
        try:
            return replaced(str(e.now(k) or ""), self.rep_find.text(), self.rep_with.text(), self.rep_case.isChecked(), self.rep_rx.isChecked())
        except re.error as x:
            raise ValueError(f"The regular expression isn't right: {x}") from x

    def _preview_replace(self, *_):
        sel = self.chosen()
        if not self.rep_find.text() or not sel:
            self.rep_prev.setText("")
            return
        try:
            vals = songs = 0
            first = ""
            for e in sel[:5000]:
                hit = False
                for k in self._replace_keys():
                    if k in e.values:
                        old = str(e.now(k) or "")
                        new = self._replaced(e, k)
                        if new != old:
                            vals += 1
                            hit = True
                            first = first or f"{old} → {new}"
                songs += hit
            self.rep_prev.setText(f"Changes {count(vals, 'value')} in {count(songs, 'song')}" + (f", such as: {first}" if first else "") + ".")
        except ValueError as x:
            self.rep_prev.setText(str(x))

    def find_replace(self):
        if not self.rep_find.text():
            self.status.setText("Type what to find first.")
            return
        n = 0
        try:
            for e in self.chosen():
                for k in self._replace_keys():
                    if k not in e.values:
                        continue
                    new = self._replaced(e, k)
                    if new == str(e.now(k) or ""):
                        continue
                    if new.strip() == str(e.values.get(k) or "").strip():
                        e.pending.pop(k, None)
                    else:
                        e.pending[k] = new if k in LONG else new.strip()
                    n += 1
                    self._dirty.add(id(e))
        except ValueError as x:
            self.status.setText(str(x))
            return
        self._after_tool(f"Replaced in {count(n, 'value')}. Save to write them.")

    def number(self):
        sel = self.chosen()
        if not sel:
            return
        discs: dict[str, list[Entry]] = {}
        for e in sel:
            discs.setdefault(str(e.now("disc") or "") if self.num_disc.isChecked() else "", []).append(e)
        for group in discs.values():
            for i, e in enumerate(group):
                self.put(e, {"track": str(i + 1), **({"tracks": str(len(group))} if self.num_total.isChecked() else {})})
        self._after_tool(f"Numbered {count(len(sel), 'song')}. Save to write them.")

    def _after_tool(self, text: str):
        self._refresh_dirty()
        self._on_selection()
        self.status.setText(text)

    # ---------------------------------------------------------------- saving and undoing
    def discard(self):
        for e in self.entries:
            if e.changed():
                e.pending.clear()
                e.rename = ""
                self._dirty.add(id(e))
        self._refresh_dirty()
        self._on_selection()
        self.status.setText("The changes not saved were let go.")

    def _what(self, todo: list[Entry]) -> str:
        keys = {k for e in todo for k in e.pending}
        names = sum(bool(e.rename) for e in todo)
        parts = []
        if keys:
            shown = [tw.LABELS[k] for k in tw.FIELDS if k in keys]
            parts.append(", ".join(shown[:4]) + (f" and {len(shown) - 4} more" if len(shown) > 4 else ""))
        if names:
            parts.append("new names")
        what = " and ".join(parts)
        return f"{what[:1].upper()}{what[1:]}: {count(len(todo), 'file')}"

    def save(self):
        if self._busy:
            return
        todo = [e for e in self.entries if e.changed() and e.readable]
        if not todo:
            return
        state = self.page.player.let_go([e.path for e in todo])     # the song playing: written first, then it goes on
        if state is not None:
            near = {os.path.normcase(x) for x in state["held"]}
            todo.sort(key=lambda e: os.path.normcase(e.path) not in near)
            self._held = (state, {e.path: os.path.join(os.path.dirname(e.path), e.rename) for e in todo if e.rename}, max(1, len(near)))
        plans = [tw.Plan(e.path, {k: v for k, v in e.pending.items() if k in e.values}, e.rename) for e in todo]
        self._start("save", lambda: self.history.write(self._what(todo), plans, self._tell, lambda: self._cancel))

    def undo_chosen(self):
        b = self._hist_batch()
        if b is None or self._busy:
            return
        files = [x for it in self.history.items(b["id"]) for x in it[:2] if x]
        state = self.page.player.let_go(files)
        if state is not None:
            self._held = (state, {}, 10 ** 9)     # an undo goes in its own order: the player goes on at the end
        self._start("undo", lambda: self.history.undo(b["id"], self._tell, lambda: self._cancel))

    def _start(self, kind: str, job):
        self._busy, self._cancel = True, False
        self.bar.show()
        self.btn_stop.show()
        self._update()

        def work():
            try:
                r = job()
            except Exception as e:       # whatever went wrong, the window says so
                r = tw.Result()
                r.failed.append(("", str(e)))
            again = {}
            for _old, new in r.done:     # for the library: read here, not in the window
                try:
                    again[new] = tagread.read(new)
                except Exception:
                    pass
            self._done.emit(kind, r, again)
        threading.Thread(target=work, daemon=True).start()

    def _tell(self, i: int, n: int, path: str):
        held = self._held
        if held is not None and i == held[2]:
            self._back.emit()
        self._progress.emit(i, n, path)

    def _take_back(self, moved: dict | None = None):
        held, self._held = self._held, None
        if held is not None:
            state, targets, _first = held
            self.page.player.take_back(state, {**targets, **(moved or {})})

    def _on_progress(self, i: int, n: int, path: str):
        self.bar.setRange(0, max(1, n))
        self.bar.setValue(i)
        self.status.setText(f"{i + 1} of {n}: {os.path.basename(path)}")

    def _on_done(self, kind: str, r, again_read: dict):
        self._busy = False
        self.bar.hide()
        self.btn_stop.hide()
        moved = {old: new for old, new in r.done}
        by = {os.path.normcase(e.path): e for e in self.entries}
        why = {os.path.normcase(p): w for p, w in r.failed if p}
        for old, new in r.done:
            e = by.get(os.path.normcase(old))
            if e is None:
                continue
            if kind == "save":
                e.pending.clear()
                e.rename = ""
            e.path, e.error = new, ""
        for e in self.entries:
            if os.path.normcase(e.path) in why:
                e.error = why[os.path.normcase(e.path)]
        self._take_back(moved)
        if moved:
            self.page.files_changed(moved, again_read)
        again = [e for e in self.entries if e.path in moved.values()]
        for e in again:
            try:
                e.values = tw.read(e.path, cover=False)
                e.readable, e.error = True, ""
            except (tw.TagError, OSError) as x:
                e.values, e.readable, e.error = {}, False, str(x)
            for k in list(e.pending):            # what was typed and is now so anyway
                if k != "cover" and str(e.pending[k]).strip() == str(e.values.get(k) or "").strip():
                    e.pending.pop(k)
        for e in self.entries:
            if e.items:
                self._show_row(e)
        self._on_selection()
        what = "Saved" if kind == "save" else "Undone"
        text = f"{what}: {count(len(r.done), 'file')}." if r.done else f"Nothing was {'saved' if kind == 'save' else 'undone'}."
        if r.stopped:
            text += " Stopped before the rest."
        if r.failed:
            text += f" {count(len(r.failed), 'file')} couldn't be: {r.failed[0][1]}"
        self.status.setText(text)
        if self.tools.currentIndex() == 4:
            self._fill_history()
            if self.hist.rowCount():
                self.hist.selectRow(0)      # what was just done, ready to be undone (or done again)
        if len(r.failed) > 1:
            box = QMessageBox(QMessageBox.Warning, paths.APP_NAME, f"{count(len(r.failed), 'file')} couldn't be {'saved' if kind == 'save' else 'undone'}; "
                              "they're as they were.", QMessageBox.Ok, self)
            box.setDetailedText("\n".join(f"{os.path.basename(p)}: {w}" for p, w in r.failed))
            box.open()
        access.announce(self, text)
        if self._close_after:
            self._close_after = False
            if not r.failed and not any(x.changed() for x in self.entries):
                self.close()

    # ---------------------------------------------------------------- history
    def _forget_old(self):
        if self.qs.value("tags/forget_on", False, type=bool):
            days = max(1, int(self.qs.value("tags/forget_days", 90, type=int)))
            try:
                self.history.forget(keep_days=days)
            except Exception:
                pass

    def _fill_history(self):
        if self._busy:
            return
        bs = self.history.batches(300)
        self._hist_rows = bs
        t = self.hist
        t.setRowCount(len(bs))
        for i, b in enumerate(bs):
            state = {"done": "", "undone": "Undone", "partly undone": "Partly undone", "writing": "Being written"}.get(b["state"], b["state"])
            if b["lost"]:
                state = (state + "; " if state else "") + f"{b['lost']} changed elsewhere"
            vals = (time.strftime("%d %b %Y, %H:%M", time.localtime(b["at"])), b["what"], str(b["files"]), state)
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if b["state"] == "undone":
                    it.setForeground(QColor(theme.TEXT_DIM))
                t.setItem(i, c, it)
        size = self.history.size()
        self.hist_note.setText(f"{count(len(bs), 'change')}; the way back takes {size / 1048576:.1f} MB." if bs else
                               "Nothing has been changed yet. Every change saved here can be undone, also after a restart.")
        if bs and not t.selectedItems():
            t.selectRow(0)
        self._hist_enable()

    def _hist_batch(self):
        rows = {i.row() for i in self.hist.selectedIndexes()}
        bs = getattr(self, "_hist_rows", [])
        return bs[min(rows)] if rows and min(rows) < len(bs) else None

    def _hist_enable(self):
        b = self._hist_batch()
        can = b is not None and b["done"] > 0
        self.btn_undo.setEnabled(can and not self._busy)
        self.btn_undo.setText("Do it again" if b is not None and b["undoes"] else "Undo")

    def _hist_files(self):
        b = self._hist_batch()
        if b is None:
            return
        files = []
        for path, new_path, state, _note in self.history.items(b["id"]):
            p = new_path if new_path and state == "done" else path
            if os.path.exists(p):
                files.append(p)
        self.open(list(dict.fromkeys(files)))

    # ---------------------------------------------------------------- closing
    def closeEvent(self, e):
        if self._busy and not self.quitting:
            self._cancel = True
        if not self.quitting and any(x.changed() for x in self.entries):
            a = QMessageBox.question(self, paths.APP_NAME, "Save the changes before closing?",
                                     QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
            if a == QMessageBox.Cancel:
                e.ignore()
                return
            if a == QMessageBox.Save:
                self._close_after = True
                self.save()
                e.ignore()
                return
            self.discard()
        e.accept()
