"""Names that are nearly the same. Albums and folders whose names are at least this alike (difflib's measure, 0.85 = 85 %) are
put together everywhere in the music player: the same song in several game folders, an album under two spellings. No Qt in here."""
from __future__ import annotations

import difflib
import re

from .tags import fold

SHARE = 0.85                        # how alike names must be, at first
NEAR = 12                           # each name is compared with this many after it, in two orders: alphabetical, and by its ending

_LEAD = re.compile(r"^[\W\d_]+")    # what's in front of the words: an id (osu! folders begin with one), a track or catalogue number
_MARKS = re.compile(r"[\W_]+")


def key(text: str) -> str:
    """The name as it's compared: small letters, without the numbers in front and without punctuation."""
    t = fold(text or "")
    t = _LEAD.sub("", t) or t
    return " ".join(_MARKS.sub(" ", t).split())


def album_key(title: str, artist: str) -> str:
    a = key(artist)
    return f"{a} {key(title)}" if a else key(title)


def groups(keys: list[str], share: float = SHARE) -> list[list[int]]:
    """The places in keys of those that belong together, in groups of two or more. Keys made by key() or album_key()."""
    n = len(keys)
    if n < 2 or not share:
        return []
    up = list(range(n))

    def top(i):
        while up[i] != i:
            up[i] = up[up[i]]
            i = up[i]
        return i
    m = difflib.SequenceMatcher(autojunk=False)
    for order in (sorted(range(n), key=lambda i: keys[i]), sorted(range(n), key=lambda i: keys[i][::-1])):
        for at, i in enumerate(order):
            a = keys[i]
            if not a:
                continue
            m.set_seq2(a)
            for j in order[at + 1:at + 1 + NEAR]:
                b = keys[j]
                if not b or top(i) == top(j):
                    continue
                if a != b:
                    m.set_seq1(b)
                    if m.real_quick_ratio() < share or m.quick_ratio() < share or m.ratio() < share:
                        continue
                up[top(j)] = top(i)
    out: dict[int, list[int]] = {}
    for i in range(n):
        out.setdefault(top(i), []).append(i)
    return [g for g in out.values() if len(g) > 1]
