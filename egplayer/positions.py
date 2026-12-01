"""Remembers where each video was stopped, so it can continue there (stored on this PC only)."""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

MIN_LENGTH = 60.0         # shorter videos always start at the beginning
MIN_LENGTH_AUDIO = 600.0  # music too; long recordings and audiobooks continue
KEEP = 2000


def norm(path: str) -> str:
    if "://" in path or path.startswith("disc:"):
        return path  # a link or a disc (sources.py)
    return os.path.normcase(os.path.abspath(path))


@dataclass(slots=True)
class Position:
    pos: float
    duration: float
    when: float
    done: bool      # watched to the end

    @property
    def fraction(self) -> float:
        return max(0.0, min(1.0, self.pos / self.duration)) if self.duration > 0 else 0.0


class Positions:
    def __init__(self, file: Path):
        self.file = file
        self.items: dict[str, Position] = {}
        self.paths: dict[str, str] = {}  # key -> path as it was opened
        self._dirty = False
        try:
            for path, pos, dur, when, done in json.loads(file.read_text(encoding="utf-8")):
                key = norm(path)
                self.items[key] = Position(float(pos), float(dur), float(when), bool(done))
                self.paths[key] = path
        except (OSError, ValueError, TypeError):
            pass

    def get(self, path: str) -> Position | None:
        return self.items.get(norm(path))

    def resume_point(self, path: str) -> float | None:
        p = self.get(path)
        return p.pos if p is not None and not p.done and p.pos > 0 else None

    def update(self, path: str, pos: float, duration: float, audio_only: bool = False) -> bool:
        """Called while `path` plays. True when the video's state changed visibly (started, finished or reset)."""
        if duration < (MIN_LENGTH_AUDIO if audio_only else MIN_LENGTH):
            return False
        key, old = norm(path), self.get(path)
        if duration - pos <= max(3.0, min(180.0, duration * 0.05)):
            return self._put(key, path, Position(0.0, duration, time.time(), True), old)
        if pos >= min(30.0, duration * 0.05):
            return self._put(key, path, Position(round(pos, 2), duration, time.time(), False), old)
        if old is not None and not old.done:  # back at the beginning
            return self.forget(path)
        return False

    def _put(self, key: str, path: str, new: Position, old: Position | None) -> bool:
        self.items[key], self.paths[key] = new, path
        self._dirty = True
        return old is None or old.done != new.done

    def mark(self, path: str, watched: bool):
        if not watched:
            self.forget(path)
            return
        key, old = norm(path), self.get(path)
        self._put(key, path, Position(0.0, old.duration if old else 0.0, time.time(), True), old)

    def forget(self, path: str) -> bool:
        key = norm(path)
        self.paths.pop(key, None)
        if self.items.pop(key, None) is None:
            return False
        self._dirty = True
        return True

    def clear(self):
        self._dirty = self._dirty or bool(self.items)
        self.items.clear()
        self.paths.clear()

    def unfinished(self) -> list[str]:
        """Paths to continue watching, most recent first."""
        keys = [k for k, p in self.items.items() if not p.done and p.pos > 0]
        keys.sort(key=lambda k: -self.items[k].when)
        return [self.paths[k] for k in keys]

    def save(self):
        if not self._dirty:
            return
        keys = sorted(self.items, key=lambda k: -self.items[k].when)
        for k in keys[KEEP:]:
            del self.items[k]
            self.paths.pop(k, None)
        rows = [[self.paths[k], p.pos, p.duration, round(p.when, 1), p.done] for k, p in self.items.items()]
        tmp = self.file.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(rows, ensure_ascii=False, separators=(",", ":")), encoding="utf-8",
                           errors="surrogatepass")
            os.replace(tmp, self.file)
            self._dirty = False
        except OSError:
            pass
