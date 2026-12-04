"""The Your own server window (Music → Your own server): the albums, artists and playlists on a Jellyfin or OpenSubsonic server
(Navidrome and the like), searched and played here (servers.py). Nothing is asked of a server until one is added; songs are fetched
whole before they play; the password itself is never kept."""
from __future__ import annotations

import hashlib
import json
import os
import threading

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton, QSplitter,
                               QStackedWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from .. import paths, theme
from . import servers as sv
from .ui import clock, count, font, long_time

SHOW = (("album", "Albums"), ("artist", "Artists"), ("playlist", "Playlists"))
ICON = 44
EMPTY = ("Play the music on your own server here: Jellyfin, or an OpenSubsonic server such as Navidrome, Gonic or Airsonic. "
         "Nothing is asked of any server until you add one. Your password isn't kept: the server gives a key for it, and that "
         "key is kept in Windows' Credential Manager.")


def saved(qs) -> list[dict]:
    try:
        got = json.loads(str(qs.value("servers/list", "") or "[]"))
        return [d for d in got if isinstance(d, dict) and d.get("id")]
    except ValueError:
        return []


def _blank(size: int) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(theme.PANEL_2))
    p.drawRoundedRect(0, 0, size, size, 5, 5)
    p.setPen(QColor(theme.TEXT_DIM))
    p.setFont(font(size * 0.42))
    p.drawText(pm.rect(), Qt.AlignCenter, "♪")
    p.end()
    return pm


def _rounded(img: QImage, size: int) -> QPixmap:
    s = img.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QPixmap.fromImage(s))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(0, 0, size, size, 5, 5)
    p.end()
    return pm


def _about(it: sv.Item) -> str:
    bits = []
    if it.kind == "album":
        bits = [it.artist, str(it.year) if it.year else "", count(it.count, "song") if it.count else ""]
    elif it.kind == "artist":
        bits = [count(it.count, "album") if it.count else "Artist"]
    elif it.kind == "playlist":
        bits = [count(it.count, "song") if it.count else "Playlist", long_time(it.duration) if it.duration else ""]
    elif it.kind == "song":
        bits = [it.artist, it.album]
    return " · ".join(b for b in bits if b)


class AddServer(QDialog):
    """A server's kind, address, name and password: tried before it's kept"""
    _tried = Signal(object, object)                 # (server, kept) or None, why not

    def __init__(self, parent, keep: sv.Secrets):
        super().__init__(parent)
        self.keep = keep
        self.result_ = None
        self.setWindowTitle("Add a server")
        self.setMinimumWidth(480)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(8)
        self.kind = QComboBox()
        for k, words in sv.KINDS.items():
            self.kind.addItem(words, k)
        self.kind.setAccessibleName("Kind of server")
        self.url = QLineEdit()
        self.url.setPlaceholderText("http://192.168.1.20:4533 or https://music.example.org")
        self.url.setAccessibleName("Address")
        self.user = QLineEdit()
        self.user.setAccessibleName("Name")
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setAccessibleName("Password")
        form.addRow("Kind", self.kind)
        form.addRow("Address", self.url)
        form.addRow("Name", self.user)
        form.addRow("Password", self.password)
        lay.addLayout(form)
        self.warn = QLabel("")
        self.warn.setWordWrap(True)
        theme.styled(self.warn, lambda: f"color: {theme.WARN};")
        self.warn.hide()
        lay.addWidget(self.warn)
        note = QLabel("The password goes to the server once, to get a key; it isn't kept.")
        note.setWordWrap(True)
        note.setProperty("dim", True)
        lay.addWidget(note)
        self.state = QLabel("")
        self.state.setWordWrap(True)
        lay.addWidget(self.state)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.go = self.buttons.addButton("Connect", QDialogButtonBox.AcceptRole)
        self.go.setDefault(True)
        self.go.setProperty("accent", True)
        self.buttons.rejected.connect(self.reject)
        self.go.clicked.connect(self._try)
        lay.addWidget(self.buttons)
        self.url.textChanged.connect(self._check)
        self._tried.connect(self._on_tried)
        self._check()

    def _check(self):
        try:
            w = sv.warning(sv.address(self.url.text())) if self.url.text().strip() else ""
        except sv.ServerError:
            w = ""
        self.warn.setText(w)
        self.warn.setVisible(bool(w))

    def _try(self):
        kind, url, user, pw = self.kind.currentData(), self.url.text().strip(), self.user.text().strip(), self.password.text()
        if not url or not user:
            self.state.setText("The address and the name are needed.")
            return
        for w in (self.kind, self.url, self.user, self.password, self.go):
            w.setEnabled(False)
        self.state.setText("Connecting…")

        def work():
            try:
                got, why = sv.add(kind, url, user, pw, self.keep), ""
            except sv.ServerError as e:
                got, why = None, str(e)
            except Exception as e:      # noqa: BLE001 - said, not raised
                got, why = None, f"That didn't work ({e})"
            try:
                self._tried.emit(got, why)
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _on_tried(self, got, why):
        for w in (self.kind, self.url, self.user, self.password, self.go):
            w.setEnabled(True)
        if got is None:
            self.state.setText(why)
            return
        self.password.clear()
        self.result_ = got
        self.accept()


class ServerWindow(QWidget):
    _got = Signal(int, object, object)          # what was asked, the answer, why not
    _cover = Signal(str, QImage)                # a picture's key, the picture

    def __init__(self, page, keep: sv.Secrets | None = None):
        super().__init__(None, Qt.Window)
        self.page, self.qs = page, page.qs
        self.keep = keep or sv.Secrets()
        self.setWindowTitle(f"Your own server — {paths.APP_NAME}")
        self.resize(1040, 680)
        self.quitting = False
        self.servers: list[sv.Server] = sv.load(saved(self.qs), self.keep)
        self.server: sv.Server | None = None
        self.items: list[sv.Item] = []          # the list at the left
        self.chosen: sv.Item | None = None
        self.songs: list[sv.Item] = []          # the songs at the right
        self._asked = 0
        self._then: dict[int, object] = {}
        self._covers: dict[str, QPixmap] = {}
        self._cover_list = 0                    # the list whose pictures are being fetched
        self._blank = _blank(ICON)
        self._big_blank = _blank(120)
        self._cover_dir = str(paths.cache_dir() / "server-covers")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        top = QHBoxLayout()
        head = QLabel("Your own server")
        head.setFont(font(15, QFont.DemiBold))
        top.addWidget(head)
        top.addSpacing(10)
        self.which = QComboBox()
        self.which.setAccessibleName("Server")
        self.which.setMinimumWidth(240)
        self.which.currentIndexChanged.connect(self._on_which)
        top.addWidget(self.which)
        self.state = QLabel("")
        self.state.setProperty("dim", True)
        top.addWidget(self.state, 1)
        add = QPushButton("Add a server…")
        add.setAutoDefault(False)
        add.clicked.connect(self.add_server)
        self.forget = QPushButton("Forget it")
        self.forget.setAutoDefault(False)
        self.forget.setToolTip("Lyrelight forgets this server and its key; nothing on the server changes")
        self.forget.clicked.connect(self._forget)
        top.addWidget(add)
        top.addWidget(self.forget)
        lay.addLayout(top)

        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        empty = QWidget()
        el = QVBoxLayout(empty)
        el.addStretch(1)
        t = QLabel("No server yet")
        t.setFont(font(15, QFont.DemiBold))
        t.setAlignment(Qt.AlignCenter)
        el.addWidget(t)
        e = QLabel(EMPTY)
        e.setWordWrap(True)
        e.setAlignment(Qt.AlignCenter)
        e.setProperty("dim", True)
        e.setMaximumWidth(560)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(e)
        row.addStretch(1)
        el.addLayout(row)
        b = QPushButton("Add a server…")
        b.setProperty("accent", True)
        b.clicked.connect(self.add_server)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(b)
        row.addStretch(1)
        el.addLayout(row)
        el.addStretch(2)
        self.stack.addWidget(empty)

        main = QSplitter(Qt.Horizontal)
        main.setChildrenCollapsible(False)
        self.stack.addWidget(main)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 6, 0)
        ll.setSpacing(6)
        self.show_kind = QComboBox()
        self.show_kind.setAccessibleName("Show")
        for k, words in SHOW:
            self.show_kind.addItem(words, k)
        self.show_kind.currentIndexChanged.connect(lambda _: self.fill())
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search the server")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search the server")
        self.search.returnPressed.connect(self._search)
        self.search.textChanged.connect(lambda t: self.fill() if not t.strip() and self._found else None)
        ll.addWidget(self.search)
        ll.addWidget(self.show_kind)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter this list")
        self.filter.setClearButtonEnabled(True)
        self.filter.setAccessibleName("Filter the list")
        self.filter.textChanged.connect(self._filter)
        ll.addWidget(self.filter)
        self.list = QListWidget()
        self.list.setIconSize(QSize(ICON, ICON))
        self.list.setUniformItemSizes(True)
        self.list.setAccessibleName("Albums, artists or playlists")
        self.list.currentRowChanged.connect(self._on_item)
        ll.addWidget(self.list, 1)
        self.list_state = QLabel("")
        self.list_state.setProperty("dim", True)
        ll.addWidget(self.list_state)
        main.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(6, 0, 0, 0)
        rl.setSpacing(8)
        about = QHBoxLayout()
        about.setSpacing(14)
        self.big = QLabel()
        self.big.setFixedSize(120, 120)
        self.big.setPixmap(self._big_blank)
        about.addWidget(self.big, 0, Qt.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.title = QLabel("")
        self.title.setFont(font(20, QFont.DemiBold))
        self.title.setWordWrap(True)
        self.sub = QLabel("")
        self.sub.setProperty("dim", True)
        self.sub.setWordWrap(True)
        words.addWidget(self.title)
        words.addWidget(self.sub)
        words.addStretch(1)
        acts = QHBoxLayout()
        acts.setSpacing(6)
        self.play_b = QPushButton("Play")
        self.play_b.setProperty("accent", True)
        self.play_b.clicked.connect(lambda: self.play())
        self.shuffle_b = QPushButton("Shuffle")
        self.shuffle_b.clicked.connect(lambda: self.play(shuffle=True))
        self.next_b = QPushButton("Play next")
        self.next_b.clicked.connect(lambda: self.play(add="next"))
        self.queue_b = QPushButton("Add to the queue")
        self.queue_b.clicked.connect(lambda: self.play(add="end"))
        for b in (self.play_b, self.shuffle_b, self.next_b, self.queue_b):
            b.setAutoDefault(False)
            acts.addWidget(b)
        acts.addStretch(1)
        words.addLayout(acts)
        about.addLayout(words, 1)
        rl.addLayout(about)
        self.table = QTreeWidget()
        self.table.setHeaderLabels(["#", "Title", "Artist", "Album", "Length"])
        self.table.setRootIsDecorated(False)
        self.table.setUniformRowHeights(True)
        self.table.setStyleSheet("QTreeWidget::item { padding: 6px 2px; }")    # rows as tall as the other song tables'
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setAccessibleName("Songs")
        h = self.table.header()
        h.setStretchLastSection(False)
        for i, mode in enumerate((QHeaderView.ResizeToContents, QHeaderView.Stretch, QHeaderView.Interactive,
                                  QHeaderView.Interactive, QHeaderView.ResizeToContents)):
            h.setSectionResizeMode(i, mode)
        h.resizeSection(2, 180)
        h.resizeSection(3, 180)
        self.table.itemActivated.connect(lambda it, _c: self.play(at=self.table.indexOfTopLevelItem(it)))
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        rl.addWidget(self.table, 1)
        main.addWidget(right)
        main.setSizes([340, 700])

        self._found = False
        self._got.connect(self._on_got)
        self._cover.connect(self._on_cover)
        self._fill_servers()

    # ------------------------------------------------------------------ servers
    def _fill_servers(self, pick: str = ""):
        pick = pick or str(self.qs.value("servers/current", "") or "")
        self.which.blockSignals(True)
        self.which.clear()
        for s in self.servers:
            words = f"{s.name or sv.KINDS.get(s.kind, s.kind)} — {s.user} at {s.url.split('://', 1)[-1]}"
            self.which.addItem(words, s.sid)
        at = max(0, next((i for i, s in enumerate(self.servers) if s.sid == pick), 0))
        self.which.setCurrentIndex(at if self.servers else -1)
        self.which.blockSignals(False)
        self.which.setVisible(bool(self.servers))
        self.forget.setVisible(bool(self.servers))
        self.stack.setCurrentIndex(1 if self.servers else 0)
        self._on_which(self.which.currentIndex())

    def _on_which(self, i: int):
        self.server = self.servers[i] if 0 <= i < len(self.servers) else None
        self._clear_right()
        self.items = []
        self.list.clear()
        if self.server is None:
            self.state.setText("")
            return
        self.qs.setValue("servers/current", self.server.sid)
        self.state.setText("Connecting…")
        s = self.server
        self._ask(s.connect, lambda name: (self.state.setText(f"Connected: {name}"), self.fill()), lambda why: self.state.setText(why))

    def add_server(self):
        d = AddServer(self, self.keep)
        if d.exec() != QDialog.Accepted or d.result_ is None:
            return
        s, kept = d.result_
        got = [x for x in saved(self.qs) if x.get("id") != kept["id"]] + [kept]
        self.qs.setValue("servers/list", json.dumps(got))
        self.servers.append(s)
        self._fill_servers(s.sid)
        self.page.tell(f"Connected to {s.name or s.url}")

    def _forget(self):
        s = self.server
        if s is None:
            return
        if QMessageBox.question(self, "Forget the server", f"Forget {s.name or s.url} and the key Lyrelight keeps for it? "
                                "Nothing on the server changes; you can add it again.") != QMessageBox.Yes:
            return
        try:
            self.keep.drop(s.sid)
        except Exception:      # noqa: BLE001 - already gone
            pass
        self.qs.setValue("servers/list", json.dumps([x for x in saved(self.qs) if x.get("id") != s.sid]))
        self.servers = [x for x in self.servers if x.sid != s.sid]
        self._fill_servers()

    # ------------------------------------------------------------------ asking a server, off the window's thread
    def _ask(self, fn, then, failed=None):
        self._asked += 1
        n = self._asked
        self._then[n] = (then, failed)

        def work():
            try:
                got, why = fn(), None
            except sv.ServerError as e:
                got, why = None, str(e)
            except Exception as e:      # noqa: BLE001 - said, not raised
                got, why = None, f"Something went wrong ({e})"
            try:
                self._got.emit(n, got, why)
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True).start()
        return n

    def _on_got(self, n: int, got, why):
        then, failed = self._then.pop(n, (None, None))
        if self.quitting:
            return
        if why is not None:
            (failed or self.page.tell)(why)
            return
        if then is not None:
            then(got)

    # ------------------------------------------------------------------ the list at the left
    def fill(self):
        s = self.server
        if s is None:
            return
        self._found = False
        kind = self.show_kind.currentData()
        self.list.clear()
        self.list_state.setText("Loading…")
        fn = {"album": s.albums, "artist": s.artists, "playlist": s.playlists}[kind]
        self._ask(fn, lambda got, k=kind, srv=s: self._show_list(got, srv) if srv is self.server and k == self.show_kind.currentData()
                  and not self._found else None, lambda why: self.list_state.setText(why))

    def _search(self):
        s, text = self.server, self.search.text().strip()
        if s is None or not text:
            return
        self._found = True
        self.list.clear()
        self.list_state.setText("Searching…")

        def shown(got, srv=s, asked=text):
            if srv is not self.server or asked != self.search.text().strip():
                return
            songs = [x for x in got if x.kind == "song"]
            self._show_list([x for x in got if x.kind != "song"], srv)
            self.list_state.setText(f"Found {count(len(self.items), 'album or artist', 'albums and artists')}, "
                                    f"{count(len(songs), 'song')}")
            if songs:
                self.list.setCurrentRow(-1)
                self.chosen = sv.Item("", "found", f"“{asked}”")
                self._show_songs(songs, f"{count(len(songs), 'song')} found on the server")
        self._ask(lambda: s.search(text), shown, lambda why: self.list_state.setText(why))

    def _show_list(self, items: list, srv):
        self.items = items
        self.list.clear()
        self._cover_list += 1
        for it in items:
            li = QListWidgetItem(self._icon(srv, it), f"{it.title or 'Without a name'}\n{_about(it)}")
            li.setToolTip(f"{it.title}\n{_about(it)}")
            self.list.addItem(li)
        self.list_state.setText(count(len(items), {"album": "album", "artist": "artist", "playlist": "playlist"}.get(
            self.show_kind.currentData(), "item")) if not self._found else "")
        self._filter(self.filter.text())
        self._fetch_covers(srv, items, self._cover_list)

    def _filter(self, text: str):
        t = text.strip().lower()
        for i, it in enumerate(self.items):
            li = self.list.item(i)
            if li is not None:
                li.setHidden(bool(t) and t not in f"{it.title} {it.artist}".lower())

    def _on_item(self, i: int):
        if not 0 <= i < len(self.items) or self.server is None:
            return
        it, s = self.items[i], self.server
        self.chosen = it
        self._clear_right(it)
        self.sub.setText("Loading…")
        self._ask(lambda: s.songs(it), lambda got, srv=s, item=it: self._show_songs(got) if srv is self.server and item is self.chosen else None,
                  lambda why: self.sub.setText(why))

    # ------------------------------------------------------------------ the songs at the right
    def _clear_right(self, it: sv.Item | None = None):
        self.songs = []
        self.table.clear()
        self.title.setText(it.title if it else "")
        self.sub.setText(_about(it) if it else "")
        key = self._key(self.server, it.cover) if it and it.cover and self.server else ""
        pm = self._covers.get(key)
        self.big.setPixmap(self._big_blank if pm is None else _rounded(pm.toImage(), 120))
        if it and it.cover and self.server and (pm is None or pm.width() < 240):
            self._fetch_covers(self.server, [it], self._cover_list, size=360)
        for b in (self.play_b, self.shuffle_b, self.next_b, self.queue_b):
            b.setEnabled(False)

    def _show_songs(self, songs: list, words: str = ""):
        self.songs = songs
        self.table.clear()
        many_albums = len({s.album for s in songs}) > 1
        for n, s in enumerate(songs, 1):
            num = str(s.track) if s.track and not many_albums else str(n)
            self.table.addTopLevelItem(QTreeWidgetItem([num, s.title or "Without a name", s.artist, s.album, clock(s.duration) if s.duration else ""]))
        self.table.setColumnHidden(3, not many_albums)
        total = sum(s.duration for s in songs)
        it = self.chosen
        if it is not None:
            self.title.setText(it.title)
        head = " · ".join(b for b in (it.artist, str(it.year) if it.year else "") if b) if it is not None and it.kind == "album" else ""
        bits = [words or head, count(len(songs), "song"), long_time(total) if total else ""]
        self.sub.setText(" · ".join(dict.fromkeys(b for b in bits if b)))
        for b in (self.play_b, self.shuffle_b, self.next_b, self.queue_b):
            b.setEnabled(bool(songs))

    def chosen_songs(self) -> list:
        picked = sorted(self.table.indexOfTopLevelItem(i) for i in self.table.selectedItems())
        return [self.songs[i] for i in picked if 0 <= i < len(self.songs)]

    def play(self, at: int = 0, shuffle: bool = False, add: str = "", only: list | None = None):
        if self.server is None:
            return
        songs = only if only is not None else self.songs
        if not songs:
            return
        it = self.chosen
        self.page.play_server(self.server, songs, at, it.title if it else "", shuffle, add)

    def _menu(self, at):
        songs = self.chosen_songs()
        if not songs:
            return
        m = QMenu(self)
        first = self.songs.index(songs[0]) if len(songs) == 1 else 0
        if len(songs) == 1:
            m.addAction("Play from here", lambda: self.play(at=first))
        else:
            m.addAction("Play these", lambda: self.play(only=songs))
        m.addAction("Play next", lambda: self.play(add="next", only=songs))
        m.addAction("Add to the queue", lambda: self.play(add="end", only=songs))
        m.exec(self.table.viewport().mapToGlobal(at))

    # ------------------------------------------------------------------ pictures
    @staticmethod
    def _key(s, cover: str) -> str:
        return f"{s.sid}|{cover}" if s is not None else cover

    def _icon(self, s, it: sv.Item) -> QIcon:
        pm = self._covers.get(self._key(s, it.cover)) if it.cover else None
        return QIcon(_rounded(pm.toImage(), ICON) if pm is not None else self._blank)

    def _fetch_covers(self, s, items: list, which: int, size: int = 160):
        have = self._covers
        want = [it.cover for it in items if it.cover and (self._key(s, it.cover) not in have or size > 160)]
        want = list(dict.fromkeys(want))[:3000]
        if not want:
            return
        os.makedirs(self._cover_dir, exist_ok=True)

        def work():
            for cover in want:
                if self.quitting or (which != self._cover_list and size != 360):
                    return
                key = self._key(s, cover)
                f = os.path.join(self._cover_dir, hashlib.sha1(f"{key}|{size}".encode("utf-8")).hexdigest()[:20] + ".img")
                data = b""
                try:
                    with open(f, "rb") as fh:
                        data = fh.read()
                except OSError:
                    data = s.cover(cover, size)
                    if data:
                        try:
                            with open(f, "wb") as fh:
                                fh.write(data)
                        except OSError:
                            pass
                img = QImage.fromData(data) if data else QImage()
                if not img.isNull():
                    try:
                        self._cover.emit(key, img)
                    except RuntimeError:
                        return
        threading.Thread(target=work, daemon=True).start()

    def _on_cover(self, key: str, img: QImage):
        old = self._covers.get(key)
        if old is None or img.width() > old.width():
            self._covers[key] = QPixmap.fromImage(img)
        pm = self._covers[key]
        for i, it in enumerate(self.items):
            if it.cover and self._key(self.server, it.cover) == key:
                li = self.list.item(i)
                if li is not None:
                    li.setIcon(QIcon(_rounded(pm.toImage(), ICON)))
        c = self.chosen
        if c is not None and c.cover and self._key(self.server, c.cover) == key:
            self.big.setPixmap(_rounded(pm.toImage(), 120))

    def closeEvent(self, e):
        super().closeEvent(e)
