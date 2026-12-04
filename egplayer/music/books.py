"""Audiobooks: told apart from music as the library is scanned, and kept apart from it: they're in the Audiobooks window, never among
the songs, albums, shuffles, song radio or Surprise me. Each book goes on where it was left, at a speed of its own, a few seconds
back so the sentence is heard again; a book in one file plays chapter by chapter, from the chapters it names. No Qt in here.

What makes a book, each with an off switch in Settings → Music: an .m4b file; the genre Audiobook (or the word in another language);
a folder called Audiobooks above it. And a folder marked as books, or as music, with the song menu or in the Audiobooks window."""
from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass, field

from .tags import fold

WORDS = {"audiobook", "audiobooks", "audio book", "audio books", "audio-book", "hörbuch", "hörbücher", "horbuch", "livre audio",
         "livres audio", "audiolibro", "audiolibros", "audiolivro", "audiolivros", "luisterboek", "luisterboeken", "ljudbok", "ljudböcker",
         "lydbog", "lydbøger", "lydbok", "äänikirja", "audiokniha", "audiobook (spoken word)"}
RULES = (("m4b", "Files ending in .m4b", True), ("genre", "The genre Audiobook, in any language", True),
         ("folder", "Inside a folder called Audiobooks", True))
SPEEDS = (0.75, 0.9, 1.0, 1.1, 1.25, 1.5, 1.75, 2.0)
BACK = 5.0                 # seconds heard again when a book goes on, at first; 0: none
DONE_LEFT = 30.0           # seconds: closer to the end than this, a book is finished


def read_rules(text: str) -> dict:
    """{key: on} from what's kept, with the defaults for what's missing; "back": seconds, "back_on"."""
    try:
        got = json.loads(text) if text else {}
    except ValueError:
        got = {}
    out = {k: bool(got.get(k, on)) for k, _t, on in RULES}
    out["back_on"] = bool(got.get("back_on", True))
    try:
        out["back"] = max(0.0, min(60.0, float(got.get("back", BACK))))
    except (TypeError, ValueError):
        out["back"] = BACK
    return out


def rules_text(r: dict) -> str:
    return json.dumps(r, sort_keys=True)


def is_book(s, rules: dict, marks: dict[str, bool]) -> bool:
    """Whether a song (tags.Song) is part of a book. marks: folder (folded) -> True (books) / False (music), the nearest wins"""
    folder = fold(os.path.dirname(s.path))
    d = folder
    while d:
        if d in marks:
            return marks[d]
        up = fold(os.path.dirname(d))
        if up == d:
            break
        d = up
    if rules.get("m4b", True) and s.path.lower().endswith(".m4b"):
        return True
    if rules.get("genre", True) and any(fold(g) in WORDS for g in s.genres):
        return True
    if rules.get("folder", True):
        parts = [fold(p) for p in os.path.normpath(os.path.dirname(s.path)).split(os.sep)]
        if any(p in WORDS for p in parts):
            return True
    return False


def key_of(author: str, book: str, path: str) -> str:
    """One book: by its title and author, or the file when it has no title of its own"""
    return f"{fold(author)}|{fold(book)}" if book else "file|" + os.path.normcase(path)


# ---------------------------------------------------------------- what's in the library
@dataclass
class Part:
    path: str
    sub: int
    title: str
    duration: float
    begin: float = 0.0
    finish: float = 0.0
    number: int = 0               # its track, or its chapter


@dataclass
class Book:
    key: str
    title: str
    author: str
    reader: str = ""
    year: int = 0
    parts: list[Part] = field(default_factory=list)
    folder: str = ""
    added: float = 0.0
    place: tuple[str, int, float] | None = None     # (path, sub, seconds into it)
    speed: float = 1.0
    done: bool = False
    at: float = 0.0               # last listened

    @property
    def duration(self) -> float:
        return sum(p.duration for p in self.parts)

    def heard(self) -> float:
        """Seconds into the book where it was left"""
        if self.done:
            return self.duration
        if not self.place:
            return 0.0
        t = 0.0
        for p in self.parts:
            if os.path.normcase(p.path) == os.path.normcase(self.place[0]) and (p.sub == self.place[1] or not p.sub):
                if not p.begin and not p.finish or p.begin <= self.place[2] < (p.finish or 1e18):
                    return t + max(0.0, self.place[2] - p.begin)
            t += p.duration
        return 0.0


def books(db) -> list[Book]:
    """Every book in the library (db: a sqlite3 connection), with where it was left; the last listened to first"""
    out: dict[str, Book] = {}
    rows = db.execute("SELECT path, sub, folder, title, author, book, reader, part, disc, duration, year, begin, finish, added FROM books "
                      "ORDER BY folder COLLATE NOCASE, disc, part, path COLLATE NOCASE, sub").fetchall()
    for path, sub, folder, title, author, book, reader, part, _disc, duration, year, begin, finish, added in rows:
        k = key_of(author or "", book or "", path)
        b = out.get(k)
        if b is None:
            b = out[k] = Book(k, book or title or os.path.splitext(os.path.basename(path))[0], author or "", reader or "", int(year or 0),
                              folder=folder or os.path.dirname(path), added=float(added or 0))
        b.parts.append(Part(path, int(sub or 0), title or os.path.splitext(os.path.basename(path))[0], float(duration or 0),
                            float(begin or 0), float(finish or 0), int(part or 0)))
    for k, path, sub, pos, at, speed, done in db.execute("SELECT key, path, sub, pos, at, speed, done FROM book_places").fetchall():
        b = out.get(k)
        if b is not None:
            b.place = (path, int(sub or 0), float(pos or 0)) if path else None
            b.at, b.speed, b.done = float(at or 0), float(speed or 1.0), bool(done)
    return sorted(out.values(), key=lambda b: (-b.at, b.author.casefold(), b.title.casefold()))


def save_place(db, key: str, path: str, sub: int, pos: float, speed: float, done: bool = False):
    db.execute("INSERT OR REPLACE INTO book_places(key, path, sub, pos, at, speed, done) VALUES(?,?,?,?,?,?,?)",
               (key, path, int(sub), round(float(pos), 2), time.time(), float(speed), int(bool(done))))


def forget_place(db, key: str):
    db.execute("DELETE FROM book_places WHERE key=?", (key,))


def mark(db, folder: str, book: bool | None):
    """A folder's songs as books (True), as music (False), or by the rules again (None); they're read again on the next scan"""
    f = fold(os.path.normpath(folder))
    if book is None:
        db.execute("DELETE FROM book_marks WHERE folder=?", (f,))
    else:
        db.execute("INSERT OR REPLACE INTO book_marks VALUES(?,?)", (f, int(book)))
    like = os.path.normpath(folder).rstrip("\\") + "\\%"
    db.execute("UPDATE files SET mtime = -1 WHERE path LIKE ? OR path IN (SELECT path FROM songs WHERE folder = ? COLLATE NOCASE) "
               "OR path IN (SELECT path FROM books WHERE folder = ? COLLATE NOCASE)", (like, os.path.normpath(folder), os.path.normpath(folder)))


def marks(db) -> dict[str, bool]:
    return {f: bool(b) for f, b in db.execute("SELECT folder, book FROM book_marks").fetchall()}


# ---------------------------------------------------------------- chapters
def chapters(path: str, ffprobe: str) -> list[tuple[float, float, str]]:
    """(begin, end, title) of each chapter the file names (an .m4b's, an MP3's), or [] when it names none"""
    try:
        p = subprocess.run([ffprobe, "-v", "error", "-show_chapters", "-of", "json", path], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=60, creationflags=0x08000000)
        got = json.loads(p.stdout or "{}").get("chapters") or []
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    out = []
    for i, c in enumerate(got):
        try:
            a, b = float(c.get("start_time")), float(c.get("end_time"))
        except (TypeError, ValueError):
            continue
        if b - a < 0.5:
            continue
        title = str((c.get("tags") or {}).get("title") or "").strip() or f"Chapter {i + 1}"
        out.append((a, b, title))
    return out if len(out) >= 2 else []


def resume_at(place: tuple[str, int, float] | None, rows, back: float) -> tuple[int, float]:
    """Which of a book's rows (with .path, .sub, .begin, .finish) it goes on from, and how many seconds into it: where it was left
    (place: path, sub, seconds into the file), back seconds before it, but not before that part's beginning. From the start if
    it was never begun, or its place isn't in it any more."""
    if not place or not rows:
        return 0, 0.0
    path, sub, pos = place
    same = [i for i, r in enumerate(rows) if os.path.normcase(r.path) == os.path.normcase(path)]
    for i in same:                      # the part the place is in, by where it is in the file (chapters may have changed)
        r = rows[i]
        a, b = r.begin or 0.0, r.finish or 0.0
        if a <= pos and (not b or pos < b):
            return i, max(0.0, pos - a - back)
    for i in same:
        if rows[i].sub == sub:
            return i, 0.0
    return 0, 0.0


def last_part(rows, path: str, sub: int) -> bool:
    return bool(rows) and os.path.normcase(rows[-1].path) == os.path.normcase(path) and rows[-1].sub == sub
