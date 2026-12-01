"""Lyrics: from the file itself, or an .lrc or .txt file beside it. No Qt in here."""
from __future__ import annotations

import os
import re
from bisect import bisect_right
from dataclasses import dataclass, field

from . import tags

_STAMP = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
_WORD = re.compile(r"<(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?>")
_META = re.compile(r"^\[(ti|ar|al|au|by|re|ve|length|offset|la|#|id|tool)\s*:(.*)\]\s*$", re.I)
MOST = 1 << 20


@dataclass
class Line:
    at: float
    text: str
    words: list[tuple[float, str]] = field(default_factory=list)  # each with when it begins


@dataclass
class Lyrics:
    lines: list[Line] = field(default_factory=list)
    timed: bool = False
    source: str = ""

    def __bool__(self):
        return bool(self.lines)

    def index(self, t: float) -> int:
        """The line that's sung, -1 before the first."""
        return bisect_right([x.at for x in self.lines], t + 0.05) - 1 if self.timed else -1


def _sec(m) -> float:
    frac = m.group(3) or ""
    return int(m.group(1)) * 60 + int(m.group(2)) + (int(frac) / 10 ** len(frac) if frac else 0.0)


def parse(text: str, source: str = "") -> Lyrics:
    text = text[:MOST].replace("\r\n", "\n").replace("\r", "\n")
    offset = 0.0
    timed: list[Line] = []
    plain: list[str] = []
    for raw in text.split("\n")[:8000]:
        line = raw.strip().lstrip("﻿")
        m = _META.match(line)
        if m:
            if m.group(1).lower() == "offset":
                try:
                    offset = max(-60.0, min(60.0, float(m.group(2)) / 1000))
                except ValueError:
                    pass
            continue
        stamps = []
        while True:
            m = _STAMP.match(line)
            if not m or len(stamps) > 60:
                break
            stamps.append(_sec(m))
            line = line[m.end():].lstrip()
        if not stamps:
            plain.append(line)
            continue
        words: list[tuple[float, str]] = []
        marks = list(_WORD.finditer(line))
        if marks:
            for a, b in zip(marks, marks[1:] + [None]):
                w = line[a.end():b.start() if b else len(line)]
                if w.strip():
                    words.append((_sec(a), w))
            if line[:marks[0].start()].strip():
                words.insert(0, (stamps[0], line[:marks[0].start()]))
            line = _WORD.sub("", line)
        for s in stamps:
            d = s - stamps[0]
            timed.append(Line(s, " ".join(line.split()), [(t + d, w) for t, w in words]))
    if timed:
        timed.sort(key=lambda x: x.at)
        for x in timed:
            x.at = max(0.0, x.at - offset)
            x.words = [(max(0.0, t - offset), w) for t, w in x.words]
        while timed and not timed[-1].text and len(timed) > 1 and not timed[-2].text:
            timed.pop()
        return Lyrics(timed, True, source)
    while plain and not plain[0]:
        plain.pop(0)
    while plain and not plain[-1]:
        plain.pop()
    return Lyrics([Line(0.0, p[:2000]) for p in plain], False, source) if any(plain) else Lyrics()


def find(path: str, sub: int = 0, title: str = "") -> Lyrics:
    """The lyrics of a song: timed ones first, wherever they are."""
    stem = os.path.splitext(path)[0]
    names = [stem + ".lrc", stem + ".txt", path + ".lrc"]
    if sub:  # one file for many songs: only lyrics under the song's own name
        safe = re.sub(r'[\\/:*?"<>|]', "_", title)
        names = [os.path.join(os.path.dirname(path), safe + e) for e in (".lrc", ".txt")] if safe else []
    best = Lyrics()
    for n in names:
        try:
            if os.path.getsize(n) > MOST:
                continue
            with open(n, "rb") as f:
                got = parse(tags.decode(f.read()), os.path.basename(n))
        except (OSError, ValueError):
            continue
        if got.timed:
            return got
        best = best or got
    if not sub:
        got = parse(tags.read(path).lyrics, "the file's tags")
        if got.timed or not best:
            return got if got else best
    return best
