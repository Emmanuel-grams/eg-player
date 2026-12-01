"""Favourites, and the watch list (which a video leaves once it has been watched). Kept on this PC only."""
from __future__ import annotations

import json
import os
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from .positions import norm

KINDS = ("favourites", "later")
KEEP = 5000


class Lists(QObject):
    changed = Signal()

    def __init__(self, file: Path, parent=None):
        super().__init__(parent)
        self.file = file
        self._items: dict[str, dict[str, str]] = {k: {} for k in KINDS}  # key -> path, the newest last
        self._timer = QTimer(self, singleShot=True, interval=800, timeout=self.save)
        self._dirty = False
        try:
            self.take(json.loads(file.read_text(encoding="utf-8")))
        except (OSError, ValueError, RecursionError):
            pass

    def take(self, data) -> None:
        for kind in KINDS:
            found = data.get(kind) if isinstance(data, dict) else None
            if isinstance(found, list):
                self._items[kind] = {norm(p): p for p in found[-KEEP:] if isinstance(p, str) and p and "\0" not in p}

    def data(self) -> dict[str, list[str]]:
        return {k: list(v.values()) for k, v in self._items.items()}

    def has(self, kind: str, path: str) -> bool:
        return bool(path) and norm(path) in self._items[kind]

    def paths(self, kind: str) -> list[str]:
        """The newest first."""
        return list(reversed(self._items[kind].values()))

    def count(self, kind: str) -> int:
        return len(self._items[kind])

    def set(self, kind: str, files: list[str], on: bool) -> None:
        items, before = self._items[kind], len(self._items[kind])
        for p in files:
            key = norm(p)
            if on and key not in items:
                items[key] = p
            elif not on:
                items.pop(key, None)
        while len(items) > KEEP:
            items.pop(next(iter(items)))
        if len(items) != before or on:
            self._dirty = True
            self._timer.start()
            self.changed.emit()

    def toggle(self, kind: str, path: str) -> bool:
        """Returns whether it's on the list now."""
        on = not self.has(kind, path)
        self.set(kind, [path], on)
        return on

    def finished(self, path: str) -> None:
        if self.has("later", path):
            self.set("later", [path], False)

    def save(self) -> None:
        self._timer.stop()
        if not self._dirty:
            return
        self._dirty = False
        try:
            tmp = self.file.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data(), ensure_ascii=False), encoding="utf-8", errors="surrogatepass")
            os.replace(tmp, self.file)
        except OSError:
            self._dirty = True
