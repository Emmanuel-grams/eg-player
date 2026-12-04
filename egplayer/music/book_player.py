"""Audiobooks as they play, in the music player's queue: each goes on where it was left, at its own speed (the music's comes back
after it), its place kept every few seconds and when it's paused; once its last part has been heard to the end it's finished."""
from __future__ import annotations

import sqlite3

from PySide6.QtCore import QObject, QTimer, Signal

from .. import paths
from . import books

LONG = 20 * 60      # seconds: a file of a book this long is looked into for its chapters


class BookPlayer(QObject):
    changed = Signal()        # a book's place, speed or being finished: the Audiobooks window shows it

    def __init__(self, page):
        super().__init__(page)
        self.page, self.lib, self.pl = page, page.lib, page.player
        self.key = ""                         # the book playing, or paused
        self.music_speed = self.pl.speed      # what music plays at, given back after a book
        self._row = None                      # its part playing: (path, sub, begin, duration, last)
        self._pos = 0.0                       # seconds into that part
        self._rows: list = []                 # the book's parts in order
        self._timer = QTimer(self, interval=5000, timeout=self.save)
        self.pl.songChanged.connect(self._on_song)
        self.pl.stateChanged.connect(self._on_state)
        self.pl.positionChanged.connect(self._on_pos)
        self.pl.settingsChanged.connect(self._on_setting)

    # ------------------------------------------------------------------ playing a book
    def back(self) -> float:
        r = self.lib.book_rules
        return float(r.get("back", books.BACK)) if r.get("back_on", True) else 0.0

    def find(self, key: str) -> books.Book | None:
        return next((b for b in self.lib.book_list() if b.key == key), None)

    def rows(self, book: books.Book) -> list:
        """A book's rows for the queue; the chapters of its long files looked for first (once: what's found is kept)"""
        probe = None
        for p in book.parts:
            if not p.sub and (len(book.parts) == 1 or p.duration >= LONG) and self.lib.book_chapters(p.path) is None:
                probe = probe or paths.ffprobe_exe()
                try:
                    self.lib.set_book_chapters(p.path, books.chapters(p.path, probe))
                except sqlite3.Error:
                    pass
        return self.lib.book_rows(book)

    def play(self, book: books.Book, at: int | None = None, start: float = 0.0, over: bool = False):
        """From where it was left (at None), from a part of it (at, start seconds into it), or from the start (over)"""
        rows = self.rows(book)
        if not rows:
            self.page.tell("This book's files can't be found. Look for music again (Music → Look for music again).")
            return
        if over or book.done:
            if book.done:
                self._forget_done(book)
            at, start = 0, 0.0
        elif at is None:
            at, start = books.resume_at(book.place, rows, self.back())
        self.save()                    # the book that played until now, where it was left
        if not self.key:
            self.music_speed = self.pl.speed
        self.key, self._row = book.key, None     # its speed is set before it begins: no jump
        self._rows = rows
        if abs(self.pl.speed - book.speed) > 1e-3:
            self.pl.set_tempo(book.speed, self.pl.pitch)
        self.page.play(rows, at, book.title, "all", start)

    def _forget_done(self, book: books.Book):
        try:
            books.save_place(self.lib.db, book.key, "", 0, 0.0, book.speed, False)
        except sqlite3.Error:
            pass
        book.done, book.place = False, None

    def set_speed(self, speed: float, book: books.Book | None = None):
        """A book's own speed: now, if it's the one playing"""
        speed = max(0.5, min(2.0, float(speed)))
        if book is None or book.key == self.key:
            self.pl.set_tempo(speed, self.pl.pitch)     # _on_setting keeps it
            return
        place = book.place or ("", 0, 0.0)
        try:
            books.save_place(self.lib.db, book.key, place[0], place[1], place[2], speed, book.done)
        except sqlite3.Error:
            return
        book.speed = speed
        self.changed.emit()

    def skip(self, seconds: float):
        """Back or forward in the book playing, across its parts"""
        pl = self.pl
        r = pl.now()
        if r is None:
            return
        t, at, items = pl.pos + seconds, pl.queue.at, pl.queue.items
        held = pl.paused and pl.playing
        if t < 0 and at > 0 and (items[at - 1].id or 0) < 0:          # into the part before
            pl._begin(at - 1, max(0.0, (items[at - 1].duration or 0) + t), held)
        elif t > (r.duration or 0) - 0.5 and at + 1 < len(items) and (items[at + 1].id or 0) < 0:    # into the next
            pl._begin(at + 1, max(0.0, t - (r.duration or 0)), held)
        else:
            pl.seek(max(0.0, t))

    def mark_done(self, book: books.Book, done: bool):
        try:
            if done:
                books.save_place(self.lib.db, book.key, "", 0, 0.0, book.speed, True)
            else:
                books.forget_place(self.lib.db, book.key)
        except sqlite3.Error:
            return
        self.changed.emit()

    # ------------------------------------------------------------------ what the player does
    def _on_song(self):
        w = self._row     # the part that played until now: its last place, finished if it was the book's last part, heard to its end
        self.save(bool(w and w[4] and w[3] - self._pos < books.DONE_LEFT))
        r = self.pl.now()
        key = self.lib.book_of(r.path, r.sub) if r is not None and (r.id or 0) < 0 else ""
        if key and key != self.key:
            book = self.find(key)
            if not self.key:
                self.music_speed = self.pl.speed
            self.key = key
            self._rows = self.lib.book_rows(book) if book else []
            if book and abs(self.pl.speed - book.speed) > 1e-3:
                self.pl.set_tempo(book.speed, self.pl.pitch)
        elif not key and self.key:
            self.key, self._rows = "", []
            if abs(self.pl.speed - self.music_speed) > 1e-3:
                self.pl.set_tempo(self.music_speed, self.pl.pitch)
        if key:
            self._row = (r.path, r.sub, r.begin or 0.0, r.duration or 0.0, books.last_part(self._rows, r.path, r.sub))
            self._pos = max(0.0, self.pl.pos)
            self.save()
        else:
            self._row = None
        self._run()

    def _run(self):
        on = bool(self.key) and self.pl.playing and not self.pl.paused
        if on and not self._timer.isActive():
            self._timer.start()
        elif not on:
            self._timer.stop()

    def _on_state(self):
        if self.key and self._row is not None:
            if not self.pl.playing and self._row[4] and self._row[3] - self._pos < books.DONE_LEFT:
                self.save(True)                   # its last part was heard to the end
            else:
                self.save()
        self._run()

    def _on_pos(self, t: float):
        if not self.key or self._row is None or not (self.pl.playing or t > 0):    # the 0 of a queue come to its end isn't a place
            return
        r = self.pl.now()
        if r is not None and r.path == self._row[0] and r.sub == self._row[1]:  # not the next song's, before it's known as the next
            self._pos = float(t)

    def _on_setting(self, what: str):
        if what == "speed" and self.key:
            b = self.find(self.key)
            if b is not None and abs(b.speed - self.pl.speed) > 1e-3:
                self.save(speed=self.pl.speed)

    def save(self, done: bool = False, speed: float | None = None):
        """The book playing: where it is now"""
        if not self.key or self._row is None:
            return
        path, sub, begin, duration, last = self._row
        at = begin + self._pos
        done = done or (last and not self.pl.playing and duration - self._pos < books.DONE_LEFT)
        try:
            books.save_place(self.lib.db, self.key, path, sub, at, self.pl.speed if speed is None else speed, done)
        except sqlite3.Error:
            return
        self.changed.emit()
