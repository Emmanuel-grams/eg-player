"""The Library look's left side: sections, playlists and the folders, as in the media browser. Folders are only made into items when
the one they're in is opened, so a library with thousands of them costs nothing."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem

from .. import theme
from ..browser import natural_key

FOLDER = "folder"


class Node:
    __slots__ = ("name", "path", "kids", "n", "total")

    def __init__(self, name: str, path: str):
        self.name, self.path = name, path
        self.kids: dict[str, Node] = {}
        self.n = self.total = 0


def tree_of(folders: list[tuple[str, int]]) -> Node:
    """Nested by the parts of their paths."""
    root = Node("", "")
    for f, n in folders:
        drive, rest = os.path.splitdrive(f)
        node, path = root, ""
        for part in [drive + "\\"] + [p for p in rest.split("\\") if p]:
            path = os.path.join(path, part) if path else part
            kid = node.kids.get(part.lower())
            if kid is None:
                kid = node.kids[part.lower()] = Node(part, path)
            kid.total += n
            node = kid
        node.n += n
    return root


def kids_of(node: Node, top: bool) -> list[tuple[str, Node]]:
    """What's in it, in order. A folder with nothing of its own and one folder in it is one with that."""
    out = []
    for kid in node.kids.values():
        label = kid.name
        while not kid.n and len(kid.kids) == 1:
            kid = next(iter(kid.kids.values()))
            label = label.rstrip("\\") + "\\" + kid.name
        if top and len(label) > 34 and "\\" in label:
            label = label[:3] + "…\\" + label.rsplit("\\", 1)[1]
        out.append((label, kid))
    return sorted(out, key=lambda x: natural_key(x[0]))


class Side(QTreeWidget):
    chosen = Signal(str, object)

    def __init__(self):
        super().__init__()
        self.setObjectName("browserTree")
        self.setAccessibleName("Sections and folders")
        self.setHeaderHidden(True)
        self.setColumnCount(2)
        self.setIndentation(14)
        self.setUniformRowHeights(True)
        self.setTextElideMode(Qt.ElideRight)
        h = self.header()
        h.setStretchLastSection(False)
        h.setSectionResizeMode(0, h.ResizeMode.Stretch)
        h.setSectionResizeMode(1, h.ResizeMode.ResizeToContents)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self._nodes: dict[str, Node] = {}
        self._root = Node("", "")
        self._folders: list | None = None
        self.currentItemChanged.connect(self._on_current)
        self.itemExpanded.connect(self._open)

    # ---- filling
    def _add(self, parent, key, text, n="", tip="") -> QTreeWidgetItem:
        it = QTreeWidgetItem([text, f"{n:,}" if isinstance(n, int) and n else ""])
        it.setData(0, Qt.UserRole, key)
        it.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
        it.setForeground(1, QColor(theme.TEXT_DIM))
        if tip:
            it.setToolTip(0, tip)
        parent.addChild(it) if parent is not None else self.addTopLevelItem(it)
        return it

    def _head(self, text: str):
        it = QTreeWidgetItem([text, ""])
        it.setFlags(Qt.NoItemFlags)
        it.setForeground(0, QColor(theme.TEXT_DIM))
        self.addTopLevelItem(it)

    def fill(self, groups: list[tuple[str, list]], folders: list[tuple[str, int]]):
        """groups: (head or "", [(key, text, number, tip)])"""
        first = not self._folders
        opened = set()

        def collect(it):
            for i in range(it.childCount()):
                c = it.child(i)
                d = c.data(0, Qt.UserRole)
                if c.isExpanded() and d:
                    opened.add(os.path.normcase(str(d[1])))
                    collect(c)
        collect(self.invisibleRootItem())
        at = self.verticalScrollBar().value()
        self.blockSignals(True)
        self.setUpdatesEnabled(False)
        self.clear()
        for head, rows in groups:
            if head and rows:
                self._head(head)
            for key, text, n, tip in rows:
                self._add(None, key, text, n, tip)
        if folders != self._folders:
            self._folders, self._root = folders, tree_of(folders)
        if self._root.kids:
            self._head("FOLDERS")
            self._put(None, self._root)
            for i in range(self.topLevelItemCount()):
                it = self.topLevelItem(i)
                d = it.data(0, Qt.UserRole)
                if d and d[0] == FOLDER and (first or os.path.normcase(d[1]) in opened):
                    self._open_again(it, opened)
        self.setUpdatesEnabled(True)
        self.blockSignals(False)
        self.verticalScrollBar().setValue(at)

    def _put(self, parent, node: Node):
        for label, kid in kids_of(node, parent is None):
            it = self._add(parent, (FOLDER, kid.path), label, kid.total, kid.path)
            self._nodes[kid.path] = kid
            if kid.kids:
                it.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)

    def _open(self, it):
        d = it.data(0, Qt.UserRole)
        if d and d[0] == FOLDER and not it.childCount():
            node = self._nodes.get(d[1])
            if node is not None:
                self._put(it, node)

    def _open_again(self, it, opened):
        self._open(it)
        it.setExpanded(True)
        for i in range(it.childCount()):
            c = it.child(i)
            if os.path.normcase(c.data(0, Qt.UserRole)[1]) in opened:
                self._open_again(c, opened)

    # ---- the chosen one
    def find(self, key) -> QTreeWidgetItem | None:
        tops = [self.topLevelItem(i) for i in range(self.topLevelItemCount())]
        if key[0] != FOLDER:
            return next((t for t in tops if t.data(0, Qt.UserRole) == key), None)
        want = os.path.normcase(str(key[1])).rstrip("\\")
        here = next((t for t in tops if (d := t.data(0, Qt.UserRole)) and d[0] == FOLDER and (want + "\\").startswith(os.path.normcase(d[1]).rstrip("\\") + "\\")), None)
        while here is not None and os.path.normcase(here.data(0, Qt.UserRole)[1]).rstrip("\\") != want:
            self._open(here)
            here = next((c for c in (here.child(i) for i in range(here.childCount()))
                         if (want + "\\").startswith(os.path.normcase(c.data(0, Qt.UserRole)[1]).rstrip("\\") + "\\")), None)
        return here

    def mark(self, *keys):
        """Shows which one is chosen: the first of these that's there."""
        it = next((x for x in (self.find(k) for k in keys) if x is not None), None)
        self.blockSignals(True)
        if it is not None:
            up = it.parent()
            while up is not None:
                up.setExpanded(True)
                up = up.parent()
        self.setCurrentItem(it)
        self.blockSignals(False)
        self.viewport().update()

    def names(self) -> list[str]:
        return [self.topLevelItem(i).text(0) for i in range(self.topLevelItemCount())]

    def _on_current(self, it, _old=None):
        d = it.data(0, Qt.UserRole) if it is not None else None
        if d:
            self.chosen.emit(*d)
