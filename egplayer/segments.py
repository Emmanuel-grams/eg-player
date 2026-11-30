"""Where a video's intro and credits are: from its chapters, or, for series, by finding the stretch of sound that
neighbouring episodes share (audio fingerprints made with FFmpeg's chromaprint, all on this PC)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
from array import array
from collections import Counter, defaultdict
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

from . import media, paths
from .positions import norm

ITEM = 0.1238            # seconds one fingerprint value stands for
HEAD, TAIL = 600.0, 300.0  # how much of the start and the end is compared
SHORTEST, LONGEST = 14.0, 150.0
SAME_BITS = 7            # differing bits (of 32) that still count as the same sound
GAP = 3.2                # seconds of difference a match may contain
LATE = 1.1               # a value describes the sound around this much later than it's numbered
EDGE, EDGE_SAME = 10, 8  # a match begins and ends where this many of so many values agree, so chance hits outside don't count

_INTRO = re.compile(r"\b(intro|opening|op\d?|main titles?|title sequence|recap|previously)\b", re.I)
_CREDITS = re.compile(r"\b(credits?|ending|outro|ed\d?|end titles?)\b", re.I)
_EPISODE = re.compile(r"(?i)(s\d{1,2}\s*[ ._-]?e\d{1,3}|\d{1,2}x\d{2}|\bep(isode)?[ ._-]?\d{1,3}\b|[ ._\-\[(]\d{1,3}(?=[ ._\-\])]|$))")


@dataclass(slots=True)
class Segment:
    kind: str       # "intro" or "credits"
    start: float
    end: float


def from_chapters(chapters: list[dict], duration: float) -> list[Segment]:
    out = []
    for i, c in enumerate(chapters):
        t0 = float(c.get("time") or 0)
        t1 = float(chapters[i + 1].get("time") or 0) if i + 1 < len(chapters) else duration
        title = c.get("title") or ""
        kind = "intro" if _INTRO.search(title) else "credits" if _CREDITS.search(title) else ""
        if kind and 4 < t1 - t0 < (300 if kind == "intro" else 1200) and (kind == "intro") == (t0 < duration * 0.5):
            out.append(Segment(kind, t0, t1))
    return out


# ------------------------------------------------------------------------------------------- fingerprints
def fingerprint(path: str, start: float, length: float) -> list[int]:
    try:
        r = media._run([paths.ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-nostdin", *media.LOCAL_ONLY, "-ss", f"{start:.3f}",
                        "-t", f"{length:.3f}", "-i", path, "-map", "0:a:0", "-vn", "-sn", "-dn", "-ac", "2", "-f", "chromaprint", "-fp_format",
                        "raw", "pipe:1"], timeout=180, binary=True, low=True)
    except (OSError, subprocess.TimeoutExpired):
        return []
    a = array("I")
    a.frombytes(r.stdout[:len(r.stdout) // 4 * 4])
    return list(a)


def shared(a: list[int], b: list[int]) -> tuple[float, float] | None:
    """The longest stretch of `a` (start, end in seconds) that also occurs in `b`."""
    if len(a) < 60 or len(b) < 60:
        return None
    where = defaultdict(list)
    for j, x in enumerate(b):
        where[x].append(j)
    votes: Counter[int] = Counter()
    for i, x in enumerate(a):
        hits = where.get(x, ())
        if len(hits) < 12:  # silence and steady tones match everywhere
            for j in hits:
                votes[i - j] += 1
    best: tuple[int, int, int, int] | None = None
    limit = int(GAP / ITEM)
    for shift, _ in votes.most_common(24):
        first = last = None
        same = 0
        for i in range(max(0, shift), min(len(a), len(b) + shift)):
            if (a[i] ^ b[i - shift]).bit_count() <= SAME_BITS:
                if first is None or i - last > limit:
                    if first is not None:
                        best = _better(best, first, last, same, shift)
                    first, same = i, 0
                last = i
                same += 1
        if first is not None:
            best = _better(best, first, last, same, shift)
    if best is None:
        return None
    _, first, last, shift = best
    fits = [(a[i] ^ b[i - shift]).bit_count() <= SAME_BITS for i in range(first, last + 1)]
    solid = [i for i in range(len(fits) - EDGE + 1) if sum(fits[i:i + EDGE]) >= EDGE_SAME]
    if not solid:
        return None
    t0, t1 = (first + solid[0]) * ITEM + LATE, (first + solid[-1] + EDGE - 1) * ITEM + LATE
    return (t0, t1) if SHORTEST <= t1 - t0 <= LONGEST else None


def _better(best, first, last, same, shift):
    n = last - first + 1
    if n * ITEM < SHORTEST or same < n * 0.6:
        return best
    return (n, first, last, shift) if best is None or n > best[0] else best


def is_silent(fp: list[int]) -> bool:
    return len(set(fp)) < len(fp) * 0.12


# ------------------------------------------------------------------------------------------- series
def siblings(path: str) -> list[str]:
    """The nearest episodes of the same series in the folder."""
    folder, name = os.path.split(path)
    if not _EPISODE.search(os.path.splitext(name)[0]):
        return []
    def series(n):
        stem = os.path.splitext(n)[0]
        m = _EPISODE.search(stem)
        return re.sub(r"[\W_]+", " ", stem[:m.start()]).strip().lower() if m else None
    mine = series(name)
    key = lambda s: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s.lower())]
    try:
        names = sorted((n for n in os.listdir(folder) if paths.is_media_file(n) and not paths.is_audio_file(n) and series(n) == mine), key=key)
    except OSError:
        return []
    i = next((k for k, n in enumerate(names) if n.lower() == name.lower()), -1)
    if i < 0 or len(names) < 2:
        return []
    near = [names[k] for k in (i + 1, i - 1, i + 2, i - 2) if 0 <= k < len(names)]
    return [os.path.join(folder, n) for n in near[:3]]


def by_sound(path: str, duration: float) -> list[Segment]:
    if not 300 <= duration <= 6000:
        return []
    out: list[Segment] = []
    head = min(HEAD, duration * 0.3)
    tail = min(TAIL, duration * 0.2)
    mine_head = fingerprint(path, 0, head)
    mine_tail = fingerprint(path, duration - tail, tail)
    votes_head, votes_tail = [], []
    for other in siblings(path):
        info = media.probe(other, background=True)
        if not info.ok or not 0.6 < info.duration / duration < 1.6:
            continue
        if not is_silent(mine_head):
            m = shared(mine_head, fingerprint(other, 0, min(HEAD, info.duration * 0.3)))
            if m:
                votes_head.append(m)
        if not is_silent(mine_tail):
            t = min(TAIL, info.duration * 0.2)
            m = shared(mine_tail, fingerprint(other, info.duration - t, t))
            if m:
                votes_tail.append(m)
        if votes_head and votes_tail:
            break
    if votes_head:
        t0, t1 = max(votes_head, key=lambda m: m[1] - m[0])
        out.append(Segment("intro", t0 if t0 > 2.5 else 0.0, t1))
    if votes_tail:
        t0, t1 = max(votes_tail, key=lambda m: m[1] - m[0])
        t0, t1 = duration - tail + t0, duration - tail + t1
        if t1 > duration * 0.85:
            out.append(Segment("credits", t0, duration if duration - t1 < 12 else t1))
    return out


class SegmentFinder(QObject):
    found = Signal(str, list)  # path, segments

    def __init__(self, parent=None):
        super().__init__(parent)
        self.file = paths.data_dir() / "segments.json"
        self._lock = threading.Lock()
        self._busy: set[str] = set()
        try:
            self._known: dict[str, list] = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._known = {}

    def look(self, path: str, duration: float):
        key = media._cache_key(path, "segments2")
        if key in self._known:
            self.found.emit(path, [Segment(*s) for s in self._known[key]])
            return
        with self._lock:
            if norm(path) in self._busy or not siblings(path):
                return
            self._busy.add(norm(path))

        def work():
            try:
                segs = by_sound(path, duration)
            except Exception:  # an odd file must not end more than this attempt
                segs = []
            with self._lock:
                self._busy.discard(norm(path))
                self._known[key] = [[s.kind, round(s.start, 2), round(s.end, 2)] for s in segs]
                while len(self._known) > 3000:
                    self._known.pop(next(iter(self._known)))
                try:
                    tmp = self.file.with_suffix(".tmp")
                    tmp.write_text(json.dumps(self._known, separators=(",", ":")), encoding="utf-8")
                    os.replace(tmp, self.file)
                except OSError:
                    pass
            try:
                self.found.emit(path, segs)
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True).start()
