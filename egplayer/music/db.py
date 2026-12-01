"""The music library: one SQLite file on this PC. The scanner's process writes the songs, the window reads them and writes what
the listener does (ratings, plays, playlists). No Qt in here."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time

from .tags import LOSSLESS, Song, fold, sort_key

VERSION = 1
VARIOUS = "Various artists"
NONE = "Songs without an album"
SHORT = 30.0    # seconds: on a scan of the whole PC, what's shorter and has no album is a sound, not a song; inside programs, also what names no artist
MUSIC = "s.sound = 0"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS songs(
  id INTEGER PRIMARY KEY, path TEXT NOT NULL, sub INTEGER NOT NULL DEFAULT 0, folder TEXT NOT NULL, mtime REAL, size INTEGER,
  title TEXT, artist TEXT, album_id INTEGER, disc INTEGER, track INTEGER, duration REAL, begin REAL, finish REAL,
  codec TEXT, rate INTEGER, bits INTEGER, channels INTEGER, bitrate INTEGER, lossless INTEGER, year INTEGER, genre TEXT,
  composer TEXT, work TEXT, movement TEXT, conductor TEXT, gain REAL, peak REAL, album_gain REAL, album_peak REAL,
  lufs REAL, true_peak REAL, bpm REAL, mkey TEXT, rating INTEGER DEFAULT 0, fav INTEGER DEFAULT 0, plays INTEGER DEFAULT 0,
  last REAL DEFAULT 0, added REAL, lyrics INTEGER DEFAULT 0, title_key TEXT, artist_key TEXT, search TEXT, error TEXT,
  UNIQUE(path, sub));
CREATE INDEX IF NOT EXISTS songs_album ON songs(album_id, disc, track);
CREATE INDEX IF NOT EXISTS songs_title ON songs(title_key);
CREATE INDEX IF NOT EXISTS songs_artist ON songs(artist_key, album_id, disc, track);
CREATE INDEX IF NOT EXISTS songs_added ON songs(added);
CREATE INDEX IF NOT EXISTS songs_folder ON songs(folder);
CREATE TABLE IF NOT EXISTS albums(
  id INTEGER PRIMARY KEY, key TEXT UNIQUE NOT NULL, title TEXT, artist TEXT, year INTEGER, cover TEXT DEFAULT '', color TEXT DEFAULT '',
  title_key TEXT, artist_key TEXT, count INTEGER DEFAULT 0, duration REAL DEFAULT 0, added REAL DEFAULT 0, last REAL DEFAULT 0,
  genre TEXT DEFAULT '', comp INTEGER DEFAULT 0, search TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS song_artists(song_id INTEGER, name TEXT, key TEXT, pos INTEGER);
CREATE INDEX IF NOT EXISTS sa_key ON song_artists(key);
CREATE INDEX IF NOT EXISTS sa_song ON song_artists(song_id);
CREATE TABLE IF NOT EXISTS song_genres(song_id INTEGER, name TEXT, key TEXT);
CREATE INDEX IF NOT EXISTS sg_key ON song_genres(key);
CREATE INDEX IF NOT EXISTS sg_song ON song_genres(song_id);
CREATE TABLE IF NOT EXISTS kept(path TEXT, sub INTEGER, rating INTEGER, fav INTEGER, plays INTEGER, last REAL, added REAL, PRIMARY KEY(path, sub));
CREATE TABLE IF NOT EXISTS playlists(id INTEGER PRIMARY KEY, name TEXT, rule TEXT DEFAULT '', pos INTEGER);
CREATE TABLE IF NOT EXISTS playlist_songs(playlist_id INTEGER, pos INTEGER, path TEXT, sub INTEGER);
CREATE INDEX IF NOT EXISTS ps_list ON playlist_songs(playlist_id, pos);
CREATE TABLE IF NOT EXISTS plays(path TEXT, sub INTEGER, at REAL, seconds REAL);
CREATE TABLE IF NOT EXISTS waves(path TEXT, sub INTEGER, mtime REAL, data BLOB, lufs REAL, peak REAL, PRIMARY KEY(path, sub));
CREATE TABLE IF NOT EXISTS facts(path TEXT, sub INTEGER, mtime REAL, size INTEGER, data TEXT, picture BLOB, at REAL, PRIMARY KEY(path, sub));
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, mtime REAL, size INTEGER, cue REAL, root TEXT);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""

COLUMNS = ("id", "path", "sub", "title", "artist", "album_id", "disc", "track", "duration", "begin", "finish", "codec", "rate", "bits", "channels",
           "bitrate", "lossless", "year", "genre", "composer", "gain", "peak", "album_gain", "album_peak", "lufs", "true_peak", "bpm", "mkey", "rating",
           "fav", "plays", "last", "added", "lyrics", "work", "movement", "conductor", "error")


class Row:
    """A song as the window sees it."""
    __slots__ = COLUMNS + ("album", "album_artist", "cover", "color")

    def __init__(self, values):
        for k, v in zip(self.__slots__, values):
            object.__setattr__(self, k, v)

    @property
    def uid(self) -> tuple[str, int]:
        return self.path, self.sub

    @property
    def format(self) -> str:
        """As the Studio look shows it: FLAC 24/96, MP3 320."""
        c = self.codec or ""
        if c == "DSD":
            return f"DSD {round((self.rate or 0) / 44100)}"
        if self.lossless and self.rate:
            khz = self.rate / 1000
            return f"{c} {self.bits or 16}/{khz:g}" if self.bits else f"{c} {khz:g} kHz"
        return f"{c} {round((self.bitrate or 0) / 1000)}" if self.bitrate else c


_SELECT = ("SELECT " + ", ".join("s." + c for c in COLUMNS) + ", coalesce(a.title, ''), coalesce(a.artist, ''), coalesce(a.cover, ''), coalesce(a.color, '')"
           " FROM songs s LEFT JOIN albums a ON a.id = s.album_id ")

_DISC = re.compile(r"^(?:cd|dis[ck]|dvd|lp|side)\s*[-_.#]?\s*(?:\d{1,2}|[a-d])\b.*$", re.I)


def album_folder(path: str) -> str:
    """The folder an album is in; its discs may have folders of their own."""
    d = os.path.dirname(path)
    return os.path.dirname(d) if _DISC.match(os.path.basename(d)) else d


def connect(file: str) -> sqlite3.Connection:
    c = sqlite3.connect(file, timeout=20, isolation_level=None, check_same_thread=False)
    try:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.execute("PRAGMA cache_size=-32000")
        c.execute("PRAGMA temp_store=MEMORY")
    except sqlite3.Error:
        c.close()  # or the file couldn't be put aside
        raise
    return c


class Library:
    def __init__(self, file: str):
        self.file = str(file)
        self.db = self._open()

    def _open(self):
        c = None
        try:
            c = connect(self.file)
            v = c.execute("PRAGMA user_version").fetchone()[0]
            if v > VERSION:  # written by a newer Lyrelight: left alone, a new one is begun beside it
                c.close()
                self.file += f".{VERSION}"
                c = connect(self.file)
            if c.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("damaged")
            self._tables(c)
            return c
        except sqlite3.OperationalError:  # in use, or the disk is full: not a reason to put the library aside
            if c is not None:
                c.close()
            raise
        except sqlite3.DatabaseError:
            if c is not None:
                c.close()
            for ext in ("", "-wal", "-shm"):
                try:
                    os.replace(self.file + ext, f"{self.file}{ext}.broken")
                except OSError:
                    pass
            c = connect(self.file)
            self._tables(c)
            return c

    @staticmethod
    def _tables(c):
        c.executescript(_SCHEMA)
        if "sound" not in {r[1] for r in c.execute("PRAGMA table_info(songs)")}:
            try:
                c.execute("ALTER TABLE songs ADD COLUMN sound INTEGER DEFAULT 0")
            except sqlite3.OperationalError:  # the window and the scanner, both at once
                if "sound" not in {r[1] for r in c.execute("PRAGMA table_info(songs)")}:
                    raise
        c.execute("CREATE INDEX IF NOT EXISTS songs_sounds ON songs(sound, duration) WHERE sound = 1")
        c.execute(f"PRAGMA user_version={VERSION}")

    def close(self):
        try:
            self.db.close()
        except sqlite3.Error:
            pass

    # ------------------------------------------------------------------ written by the scanner
    def known(self) -> dict[str, tuple[float, int, float, str]]:
        """path: (changed, size, its CUE sheet's, how it was found: see scan.py)"""
        return {p: (m, z, c, r or "") for p, m, z, c, r in self.db.execute("SELECT path, mtime, size, cue, root FROM files")}

    def _album(self, s: Song, cache: dict) -> int:
        folder = album_folder(s.path)
        who = s.albumartist or (VARIOUS if s.comp else "")
        if not s.album:
            key = "none|" + os.path.normcase(folder)
            title, artist = os.path.basename(folder) or NONE, ""
        elif s.albumid:
            key, title, artist = "id|" + s.albumid, s.album, who
        elif who:
            key, title, artist = f"a|{fold(s.album)}|{fold(who)}|{s.year if not s.comp else ''}", s.album, who
        else:  # without the album's artist, its folder says what belongs together
            key, title, artist = f"f|{fold(s.album)}|{os.path.normcase(folder)}", s.album, ""
        if key in cache:
            return cache[key]
        r = self.db.execute("SELECT id FROM albums WHERE key=?", (key,)).fetchone()
        if r:
            cache[key] = r[0]
            return r[0]
        cur = self.db.execute("INSERT INTO albums(key, title, artist, year, comp, title_key, artist_key) VALUES(?,?,?,?,?,?,?)",
                              (key, title, artist, s.year, int(s.comp), sort_key(title), sort_key(artist)))
        cache[key] = cur.lastrowid
        return cur.lastrowid

    def put(self, songs: list[Song], mtime: float, size: int, now: float, cache: dict, whole: bool = False, inside: bool = False):
        """whole: found on a scan of the whole PC, not in a folder of music. inside: in a program, a game or Windows."""
        for s in songs:
            sound = whole and not s.album and not s.sub and (0 < s.duration < SHORT or inside and not (s.artist and s.duration))
            old = self.db.execute("SELECT id, rating, fav, plays, last, added FROM songs WHERE path=? AND sub=?", (s.path, s.sub)).fetchone()
            kept = old[1:] if old else self.db.execute("SELECT rating, fav, plays, last, added FROM kept WHERE path=? AND sub=?", (s.path, s.sub)).fetchone()
            rating, fav, plays, last, added = kept or (s.rating, 0, 0, 0, now)
            album = None if sound else self._album(s, cache)
            artist = s.artist or ""
            search = fold(" ".join((s.title, artist, s.album, s.albumartist, s.composer, " ".join(s.genres), os.path.basename(s.path))))
            vals = (s.path, s.sub, os.path.dirname(s.path), mtime, size, s.title, artist, album, s.disc, s.track, s.duration, s.begin, s.end, s.codec, s.rate,
                    s.bits, s.channels, s.bitrate, int(s.codec in LOSSLESS), s.year, "; ".join(s.genres), s.composer, s.work, s.movement, s.conductor,
                    s.gain, s.peak, s.album_gain, s.album_peak, s.bpm, s.key, rating or 0, fav or 0, plays or 0, last or 0, added or now,
                    int(bool(s.lyrics)), sort_key(s.title), fold(s.sort) if s.sort else sort_key(artist), search, s.error, int(sound))
            names = ("path, sub, folder, mtime, size, title, artist, album_id, disc, track, duration, begin, finish, codec, rate, bits, channels, bitrate, "
                     "lossless, year, genre, composer, work, movement, conductor, gain, peak, album_gain, album_peak, bpm, mkey, rating, fav, plays, last, "
                     "added, lyrics, title_key, artist_key, search, error, sound")
            if old:
                sid = old[0]
                self.db.execute(f"UPDATE songs SET ({names})=({','.join('?' * len(vals))}) WHERE id=?", (*vals, sid))
                self.db.execute("DELETE FROM song_artists WHERE song_id=?", (sid,))
                self.db.execute("DELETE FROM song_genres WHERE song_id=?", (sid,))
            else:
                sid = self.db.execute(f"INSERT INTO songs({names}) VALUES({','.join('?' * len(vals))})", vals).lastrowid
            if sound:
                continue
            self.db.executemany("INSERT INTO song_artists VALUES(?,?,?,?)", [(sid, a, fold(a), i) for i, a in enumerate(s.artists)])
            self.db.executemany("INSERT INTO song_genres VALUES(?,?,?)", [(sid, g, fold(g)) for g in s.genres])

    def drop(self, path: str):
        self.db.execute("INSERT OR REPLACE INTO kept SELECT path, sub, rating, fav, plays, last, added FROM songs WHERE path=? AND (rating>0 OR fav>0 OR plays>0)", (path,))
        for (sid,) in self.db.execute("SELECT id FROM songs WHERE path=?", (path,)).fetchall():
            self.db.execute("DELETE FROM song_artists WHERE song_id=?", (sid,))
            self.db.execute("DELETE FROM song_genres WHERE song_id=?", (sid,))
        self.db.execute("DELETE FROM songs WHERE path=?", (path,))
        self.db.execute("DELETE FROM files WHERE path=?", (path,))

    def tidy(self):
        """What albums add up to, after a scan."""
        c = self.db
        c.execute("BEGIN")
        c.execute("DELETE FROM albums WHERE id NOT IN (SELECT DISTINCT album_id FROM songs WHERE album_id IS NOT NULL)")
        c.execute("""UPDATE albums SET (count, duration, added, last, year) =
                     (SELECT count(*), sum(duration), max(added), max(last), coalesce(nullif(max(s.year), 0), 0) FROM songs s WHERE s.album_id = albums.id)""")
        for aid, title, artist, comp in c.execute("SELECT id, title, artist, comp FROM albums WHERE key LIKE 'f|%' OR key LIKE 'none|%' OR key LIKE 'id|%'").fetchall():
            if artist:
                continue
            who = c.execute("SELECT artist, count(*) n FROM songs WHERE album_id=? GROUP BY artist_key ORDER BY n DESC LIMIT 2", (aid,)).fetchall()
            name = who[0][0] if len(who) == 1 else VARIOUS if who else ""
            if len(who) > 1:  # one who is on all of them, with guests
                total = c.execute("SELECT count(*) FROM songs WHERE album_id=?", (aid,)).fetchone()[0]
                r = c.execute("SELECT name FROM song_artists JOIN songs ON songs.id=song_id WHERE album_id=? GROUP BY key HAVING count(DISTINCT song_id)>=? ORDER BY count(*) DESC LIMIT 1",
                              (aid, max(2, total * 0.8))).fetchone()
                name = r[0] if r else VARIOUS
            c.execute("UPDATE albums SET artist=?, artist_key=? WHERE id=?", (name, sort_key(name), aid))
        c.execute("""UPDATE albums SET genre = coalesce((SELECT g.name FROM song_genres g JOIN songs s ON s.id = g.song_id WHERE s.album_id = albums.id
                     GROUP BY g.key ORDER BY count(*) DESC LIMIT 1), '')""")
        for aid, t, a, g in c.execute("SELECT id, title, artist, genre FROM albums").fetchall():
            c.execute("UPDATE albums SET search=? WHERE id=?", (fold(f"{t} {a} {g}"), aid))
        c.execute("COMMIT")

    # ------------------------------------------------------------------ read by the window
    @staticmethod
    def _words(text: str, col: str) -> tuple[str, list]:
        words = fold(text).split()[:8]
        return " AND ".join(f"{col} LIKE ? ESCAPE '\\'" for _ in words), ["%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%" for w in words]

    def songs(self, where: str = "", args=(), order: str = "", limit: int = 0) -> list[Row]:
        q = _SELECT + (f"WHERE {where} " if where else "") + (f"ORDER BY {order} " if order else "") + (f"LIMIT {int(limit)}" if limit else "")
        return [Row(r) for r in self.db.execute(q, args)]

    def ids(self, where: str = "", args=(), order: str = "") -> list[int]:
        q = "SELECT s.id FROM songs s LEFT JOIN albums a ON a.id = s.album_id " + (f"WHERE {where} " if where else "") + (f"ORDER BY {order}" if order else "")
        return [r[0] for r in self.db.execute(q, args)]

    def rows(self, ids: list[int]) -> dict[int, Row]:
        out: dict[int, Row] = {}
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            for r in self.db.execute(_SELECT + f"WHERE s.id IN ({','.join('?' * len(part))})", part):
                out[r[0]] = Row(r)
        return out

    def by_path(self, path: str, sub: int = 0) -> Row | None:
        r = self.db.execute(_SELECT + "WHERE s.path=? COLLATE NOCASE AND s.sub=?", (path, sub)).fetchone()
        return Row(r) if r else None

    def albums(self, search: str = "", order: str = "added", where: str = "", args=()) -> list[tuple]:
        """(id, title, artist, year, cover, count, duration, genre, color)"""
        parts, vals = [], []
        if search:
            w, v = self._words(search, "search")
            if w:
                parts.append(w)
                vals += v
        if where:
            parts.append(f"id IN (SELECT s.album_id FROM songs s LEFT JOIN albums a ON a.id = s.album_id WHERE {where})")
            vals += list(args)
        o = {"added": "added DESC, title_key", "title": "title_key, artist_key", "artist": "artist_key, year, title_key", "year": "year DESC, title_key",
             "played": "last DESC, title_key", "random": "random()"}.get(order, "title_key")
        return self.db.execute("SELECT id, title, artist, year, cover, count, duration, genre, color FROM albums" + (" WHERE " + " AND ".join(parts) if parts else "") + " ORDER BY " + o, vals).fetchall()

    def album_songs(self, album: int) -> list[Row]:
        return self.songs("s.album_id=?", (album,), "s.disc, s.track, s.path, s.sub")

    def artists(self, search: str = "") -> list[tuple]:
        """(name, songs, albums, a cover)"""
        w, v = self._words(search, "x.key")
        return self.db.execute("SELECT min(x.name), count(DISTINCT x.song_id), count(DISTINCT s.album_id), max(coalesce(a.cover, '')) FROM song_artists x JOIN songs s ON s.id = x.song_id "
                               "LEFT JOIN albums a ON a.id = s.album_id " + (f"WHERE {w} " if w else "") + "GROUP BY x.key ORDER BY x.key", v).fetchall()

    def genres(self) -> list[tuple]:
        return self.db.execute("SELECT min(name), count(*) FROM song_genres GROUP BY key ORDER BY key").fetchall()

    def composers(self) -> list[tuple]:
        return self.db.execute("SELECT composer, count(*) FROM songs WHERE composer<>'' AND sound=0 GROUP BY composer COLLATE NOCASE ORDER BY composer COLLATE NOCASE").fetchall()

    def years(self) -> list[tuple]:
        return self.db.execute("SELECT year, count(*) FROM songs WHERE year>0 GROUP BY year ORDER BY year DESC").fetchall()

    def folders(self) -> list[tuple]:
        return self.db.execute("SELECT folder, count(*) FROM songs GROUP BY folder ORDER BY folder COLLATE NOCASE").fetchall()

    def counts(self) -> tuple[int, int, float]:
        s, d = self.db.execute("SELECT count(*), coalesce(sum(duration), 0) FROM songs").fetchone()
        n, short = self.db.execute("SELECT count(*), coalesce(sum(duration), 0) FROM songs WHERE sound = 1").fetchone()
        s, d = s - n, d - short
        return s, self.db.execute("SELECT count(*) FROM albums").fetchone()[0], d

    def sounds(self) -> int:
        return self.db.execute("SELECT count(*) FROM songs WHERE sound = 1").fetchone()[0]

    # ------------------------------------------------------------------ what the listener does
    def rate(self, ids: list[int], stars: int):
        self.db.executemany("UPDATE songs SET rating=? WHERE id=?", [(max(0, min(5, stars)), i) for i in ids])

    def favourite(self, ids: list[int], on: bool):
        self.db.executemany("UPDATE songs SET fav=? WHERE id=?", [(int(on), i) for i in ids])

    def played(self, row: Row, seconds: float):
        now = time.time()
        self.db.execute("UPDATE songs SET plays=plays+1, last=? WHERE id=?", (now, row.id))
        self.db.execute("UPDATE albums SET last=? WHERE id=?", (now, row.album_id))
        self.db.execute("INSERT INTO plays VALUES(?,?,?,?)", (row.path, row.sub, now, seconds))

    def wave(self, path: str, sub: int):
        """(data, lufs, peak) or None"""
        return self.db.execute("SELECT data, lufs, peak, mtime FROM waves WHERE path=? AND sub=?", (path, sub)).fetchone()

    def set_wave(self, path: str, sub: int, mtime: float, data: bytes, lufs: float | None, peak: float | None):
        self.db.execute("INSERT OR REPLACE INTO waves VALUES(?,?,?,?,?,?)", (path, sub, mtime, data, lufs, peak))
        self.db.execute("UPDATE songs SET lufs=?, true_peak=? WHERE path=? AND sub=?", (lufs, peak, path, sub))

    def facts(self, path: str, sub: int):
        """What was measured in it, with the picture of its frequencies; None if it has changed since. Called by another thread."""
        c = connect(self.file)
        try:
            r = c.execute("SELECT data, picture, mtime, size FROM facts WHERE path=? AND sub=?", (path, sub)).fetchone()
            st = os.stat(path)
            if r is None or abs(r[2] - st.st_mtime) > .01 or r[3] != st.st_size:
                return None
            return {**json.loads(r[0]), "kept": True}, r[1] or b""
        except (OSError, ValueError, TypeError, sqlite3.Error):
            return None
        finally:
            c.close()

    def set_facts(self, path: str, sub: int, data: dict, picture: bytes):
        st = os.stat(path)
        self.db.execute("INSERT OR REPLACE INTO facts VALUES(?,?,?,?,?,?,?)", (path, sub, st.st_mtime, st.st_size, json.dumps(data), picture, time.time()))
        self.db.execute("DELETE FROM facts WHERE rowid IN (SELECT rowid FROM facts ORDER BY at DESC LIMIT -1 OFFSET 3000)")  # pictures take room

    def set_cover(self, album: int, cover: str, color: str):
        self.db.execute("UPDATE albums SET cover=?, color=? WHERE id=?", (cover, color, album))

    # ------------------------------------------------------------------ playlists
    def playlists(self) -> list[tuple]:
        """(id, name, rule)"""
        return self.db.execute("SELECT id, name, rule FROM playlists ORDER BY pos, name COLLATE NOCASE").fetchall()

    def new_playlist(self, name: str, rule: str = "") -> int:
        pos = self.db.execute("SELECT coalesce(max(pos), 0) + 1 FROM playlists").fetchone()[0]
        return self.db.execute("INSERT INTO playlists(name, rule, pos) VALUES(?,?,?)", (name[:120], rule, pos)).lastrowid

    def rename_playlist(self, pid: int, name: str):
        self.db.execute("UPDATE playlists SET name=? WHERE id=?", (name[:120], pid))

    def set_rule(self, pid: int, rule: str):
        self.db.execute("UPDATE playlists SET rule=? WHERE id=?", (rule, pid))

    def delete_playlist(self, pid: int):
        self.db.execute("DELETE FROM playlists WHERE id=?", (pid,))
        self.db.execute("DELETE FROM playlist_songs WHERE playlist_id=?", (pid,))

    def add_to_playlist(self, pid: int, uids: list[tuple[str, int]]):
        pos = self.db.execute("SELECT coalesce(max(pos), 0) FROM playlist_songs WHERE playlist_id=?", (pid,)).fetchone()[0]
        self.db.executemany("INSERT INTO playlist_songs VALUES(?,?,?,?)", [(pid, pos + i + 1, p, s) for i, (p, s) in enumerate(uids)])

    def set_playlist(self, pid: int, uids: list[tuple[str, int]]):
        self.db.execute("BEGIN")
        self.db.execute("DELETE FROM playlist_songs WHERE playlist_id=?", (pid,))
        self.db.executemany("INSERT INTO playlist_songs VALUES(?,?,?,?)", [(pid, i + 1, p, s) for i, (p, s) in enumerate(uids)])
        self.db.execute("COMMIT")

    def playlist_ids(self, pid: int) -> list[int]:
        return [r[0] for r in self.db.execute("SELECT s.id FROM playlist_songs p JOIN songs s ON s.path = p.path AND s.sub = p.sub WHERE p.playlist_id=? ORDER BY p.pos", (pid,))]

    def find_paths(self, paths: list[str]) -> list[int]:
        out = []
        for p in paths:
            r = self.db.execute("SELECT id FROM songs WHERE path=? COLLATE NOCASE ORDER BY sub", (p,)).fetchall()
            out += [x[0] for x in r]
        return out


# ---------------------------------------------------------------------- filters written as text
# "format is lossless and rating at least 3", "year 1990..1999 or genre is jazz", "not played", "artist has nora"
_FIELDS = {"title": ("s.title_key", "t"), "artist": ("s.artist_key", "t"), "album": ("a.title_key", "t"), "composer": ("s.composer", "t"), "genre": ("s.genre", "t"),
           "folder": ("s.path", "t"), "path": ("s.path", "t"), "year": ("s.year", "n"), "rating": ("s.rating", "n"), "plays": ("s.plays", "n"), "bpm": ("s.bpm", "n"),
           "key": ("s.mkey", "t"), "rate": ("s.rate / 1000.0", "n"), "bits": ("s.bits", "n"), "bitrate": ("s.bitrate / 1000.0", "n"), "loudness": ("s.lufs", "n"),
           "length": ("s.duration / 60.0", "n"), "track": ("s.track", "n"), "disc": ("s.disc", "n"), "format": ("s.codec", "f"), "codec": ("s.codec", "f"),
           "added": ("s.added", "d"), "last": ("s.last", "d"), "channels": ("s.channels", "n")}
_WORDS = {"lossless": "s.lossless = 1", "lossy": "s.lossless = 0", "favourite": "s.fav = 1", "favorite": "s.fav = 1", "loved": "s.fav = 1", "played": "s.plays > 0",
          "unplayed": "s.plays = 0", "rated": "s.rating > 0", "unrated": "s.rating = 0", "hires": "(s.lossless = 1 AND (s.bits > 16 OR s.rate > 48000))",
          "lyrics": "s.lyrics = 1", "compilation": "a.comp = 1"}
_TOKEN = re.compile(r'\s*("(?:[^"\\]|\\.)*"|\(|\)|>=|<=|<>|!=|=|>|<|\.\.|[^\s()"<>=!]+)')


class FilterError(ValueError):
    pass


def _tokens(text: str) -> list[str]:
    out, at = [], 0
    text = text.strip()[:600]
    while at < len(text):
        m = _TOKEN.match(text, at)
        if not m:
            raise FilterError(f"Can't read “{text[at:at + 12]}”")
        out.append(m.group(1))
        at = m.end()
    return out


def compile_filter(text: str) -> tuple[str, list]:
    """SQL for a filter. Words that aren't a filter search everywhere. The SQL is made of fixed pieces only; every value is a parameter."""
    toks = _tokens(text)
    pos = 0

    def peek(n=0):
        return toks[pos + n].lower() if pos + n < len(toks) else ""

    def word():
        nonlocal pos
        if pos >= len(toks):
            raise FilterError("Something is missing at the end")
        t = toks[pos]
        pos += 1
        return t[1:-1].replace('\\"', '"') if t.startswith('"') else t

    def number(t):
        try:
            return float(t.replace(",", ".").rstrip("k"))
        except ValueError:
            raise FilterError(f"“{t}” should be a number") from None

    def days(t):
        m = re.match(r"^(\d+)\s*(d|day|days|w|week|weeks|m|month|months|y|year|years)?$", t.lower())
        if not m:
            raise FilterError(f"“{t}” should be like 30 days")
        unit = m.group(2) or ("days" if peek() not in ("day", "days", "week", "weeks", "month", "months", "year", "years") else word().lower())
        return int(m.group(1)) * {"d": 1, "w": 7, "m": 30.5, "y": 365.25}[unit[0]] * 86400

    def like(col, v, exact, args):
        v = fold(v) if col.endswith("_key") else v
        if exact and col == "s.genre":
            args.append(fold(v))
            return "EXISTS (SELECT 1 FROM song_genres g WHERE g.song_id = s.id AND g.key = ?)"
        if col == "s.artist_key":
            args.append(fold(v) if exact else "%" + fold(v).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
            return "EXISTS (SELECT 1 FROM song_artists x WHERE x.song_id = s.id AND x.key " + ("= ?)" if exact else "LIKE ? ESCAPE '\\')")
        esc = v.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        args.append(esc if exact else f"%{esc}%")
        return f"{col} LIKE ? ESCAPE '\\'"

    def term(args) -> str:
        nonlocal pos
        t = peek()
        if t == "not":
            pos += 1
            return f"NOT coalesce(({term(args)}), 0)"
        if t == "(":
            pos += 1
            s = either(args)
            if peek() != ")":
                raise FilterError("A ) is missing")
            pos += 1
            return f"({s})"
        if t in ("never",) and peek(1) == "played":
            pos += 2
            return _WORDS["unplayed"]
        if t in _FIELDS and (peek(1) in ("is", "has", "at", "over", "under", "before", "after", "from", "in", "within", "not", "=", "!=", "<>", ">", "<", ">=", "<=", "contains", "like", "..")
                             or (_FIELDS[t][1] in "nd" and re.match(r"^[-\d]", peek(1) or "x"))):
            col, kind = _FIELDS[t]
            pos += 1
            op = peek()
            neg = False
            if op in ("is", "has", "at", "over", "under", "before", "after", "from", "in", "within", "=", "!=", "<>", ">", "<", ">=", "<=", "contains", "like"):
                pos += 1
            elif op == "not":
                pos += 1
                neg, op = True, "is"
            else:
                op = "is"
            if op == "is" and peek() == "not":
                pos += 1
                neg = True
            if op in ("!=", "<>"):
                neg, op = True, "is"
            if op == "=":
                op = "is"
            if op == "at":
                w = word().lower()
                if w not in ("least", "most"):
                    raise FilterError("“at” needs “least” or “most”")
                op = ">=" if w == "least" else "<="
            op = {"over": ">", "after": ">", "under": "<", "before": "<", "from": ">="}.get(op, op)
            if kind == "d":
                if op in ("in", "within") and peek() == "last":
                    pos += 1
                d = days(word())
                args.append(time.time() - d)
                s = f"{col} {'>' if op in ('in', 'within', 'is', '<', '<=') else '<'} ?"
                if col == "s.last" and "<" in s:
                    s = f"({s} AND s.plays > 0)"
            elif kind == "n":
                v = word()
                if ".." in v:
                    a, b = v.split("..", 1)
                    args += [number(a or "-1e9"), number(b or "1e9")]
                    s = f"{col} BETWEEN ? AND ?"
                elif peek() == ".." or v.endswith("-") and False:
                    pos += 1
                    args += [number(v), number(word())]
                    s = f"{col} BETWEEN ? AND ?"
                else:
                    args.append(number(v))
                    if op not in (">", "<", ">=", "<="):
                        s = f"abs({col} - ?) < 0.051" if "/" in col else f"{col} = ?"
                    else:
                        s = f"{col} {op} ?"
                if col in ("s.year", "s.bpm") and ("<" in s or "BETWEEN" in s):
                    s = f"({s} AND {col} > 0)"
            elif kind == "f":
                v = word()
                s = _WORDS[v.lower()] if v.lower() in ("lossless", "lossy", "hires") else like(col, v, True, args)
            else:
                s = like(col, word(), op == "is", args)
            return f"NOT coalesce(({s}), 0)" if neg else s
        if t in _WORDS:
            pos += 1
            return _WORDS[t]
        w = word()
        if w in (")", "=", ">", "<", ">=", "<=", "!=", "<>", ".."):
            raise FilterError(f"“{w}” doesn't fit here")
        args.append("%" + fold(w).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        return "s.search LIKE ? ESCAPE '\\'"

    def both(args) -> str:
        nonlocal pos
        parts = [term(args)]
        while pos < len(toks) and peek() not in ("or", ")"):
            if peek() == "and":
                pos += 1
            parts.append(term(args))
        return " AND ".join(parts)

    def either(args) -> str:
        nonlocal pos
        parts = [both(args)]
        while peek() == "or":
            pos += 1
            parts.append(both(args))
        return " OR ".join(f"({p})" for p in parts) if len(parts) > 1 else parts[0]

    if not toks:
        return "", []
    args: list = []
    try:
        sql = either(args)
    except RecursionError:
        raise FilterError("Too many brackets") from None
    if pos < len(toks):
        raise FilterError(f"“{toks[pos]}” doesn't fit here")
    return sql, args


def rule_text(rule: str) -> tuple[str, str, int]:
    """(filter, order, limit) of a playlist that fills itself."""
    try:
        d = json.loads(rule)
        return str(d.get("filter", "")), str(d.get("order", "added")), int(d.get("limit", 0))
    except (ValueError, TypeError, AttributeError):
        return "", "added", 0


ORDERS = {"added": "s.added DESC, s.album_id, s.disc, s.track", "title": "s.title_key", "artist": "s.artist_key, a.year, a.title_key, s.disc, s.track",
          "album": "a.title_key, s.album_id, s.disc, s.track", "year": "s.year DESC, a.title_key, s.disc, s.track", "played": "s.last DESC", "plays": "s.plays DESC",
          "rating": "s.rating DESC, s.artist_key", "length": "s.duration", "random": "random()"}
