"""The music library: one SQLite file on this PC. The scanner's process writes the songs, the window reads them and writes what
the listener does (ratings, plays, playlists). No Qt in here."""
from __future__ import annotations

import array
import json
import os
import re
import sqlite3
import time

from . import alike, books
from .tags import LOSSLESS, Song, fold, sort_key, split_artists

VERSION = 1
VARIOUS = "Various artists"
NONE = "Songs without an album"
LEAST = 59.0    # seconds, at first: a sound file shorter than this isn't music to Lyrelight, and isn't in the library at all. 0: no such rule
SMALL = 3       # songs, at first: an album of fewer joins the others from the folder it came from. 0: no such rule
SINGLES = "Singles"   # what's left of them, from no place with enough of them
# A folder by one of these names says little by itself: the one it's in is named, too ("osu! Songs")
PLAIN = {"songs", "song", "music", "audio", "sound", "sounds", "sfx", "bgm", "data", "resources", "rsrc", "res", "assets", "mods", "common",
         "local", "files", "media", "mp3", "tracks", "ost", "soundtrack", "nongs", "content", "custom", "downloads", "download"}
FIELDS = "2"     # what's kept of the tags. Another: every file is read again on the next scan, once
SAME = 3.0       # seconds: songs of the same name, by the same artist, that last as long within this, are the same song twice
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
CREATE TABLE IF NOT EXISTS held(path TEXT, sub INTEGER, at REAL, PRIMARY KEY(path, sub));
CREATE TABLE IF NOT EXISTS playlists(id INTEGER PRIMARY KEY, name TEXT, rule TEXT DEFAULT '', pos INTEGER);
CREATE TABLE IF NOT EXISTS playlist_songs(playlist_id INTEGER, pos INTEGER, path TEXT, sub INTEGER);
CREATE INDEX IF NOT EXISTS ps_list ON playlist_songs(playlist_id, pos);
CREATE TABLE IF NOT EXISTS plays(path TEXT, sub INTEGER, at REAL, seconds REAL);
CREATE INDEX IF NOT EXISTS plays_at ON plays(at);
CREATE TABLE IF NOT EXISTS waves(path TEXT, sub INTEGER, mtime REAL, data BLOB, lufs REAL, peak REAL, PRIMARY KEY(path, sub));
CREATE TABLE IF NOT EXISTS facts(path TEXT, sub INTEGER, mtime REAL, size INTEGER, data TEXT, picture BLOB, at REAL, PRIMARY KEY(path, sub));
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, mtime REAL, size INTEGER, cue REAL, root TEXT);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS folder_alike(key TEXT PRIMARY KEY, path TEXT, head TEXT);
CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY, path TEXT NOT NULL, at REAL NOT NULL, till REAL, text TEXT DEFAULT '', made REAL);
CREATE INDEX IF NOT EXISTS notes_path ON notes(path, at);
CREATE TABLE IF NOT EXISTS credits(song_id INTEGER, role TEXT, name TEXT, key TEXT);
CREATE TABLE IF NOT EXISTS analysis(path TEXT, sub INTEGER, ver INTEGER, duration REAL, bpm REAL, conf REAL, clear REAL, period REAL, phase REAL,
  key INTEGER, minor INTEGER, key_conf REAL, down INTEGER, energy REAL, loud REAL, onset REAL, bright REAL, music_from REAL, music_to REAL,
  length REAL, beats BLOB, cut INTEGER, vec BLOB, at REAL, PRIMARY KEY(path, sub));
CREATE INDEX IF NOT EXISTS credits_key ON credits(key);
CREATE TABLE IF NOT EXISTS remaster(path TEXT, sub INTEGER, ver INTEGER, duration REAL, data TEXT, at REAL, PRIMARY KEY(path, sub));
CREATE INDEX IF NOT EXISTS credits_song ON credits(song_id);
CREATE TABLE IF NOT EXISTS books(path TEXT, sub INTEGER, folder TEXT, mtime REAL, size INTEGER, title TEXT, author TEXT, book TEXT, reader TEXT,
  genre TEXT, part INTEGER, disc INTEGER, duration REAL, year INTEGER, begin REAL, finish REAL, codec TEXT, rate INTEGER, bits INTEGER, channels INTEGER,
  bitrate INTEGER, added REAL, PRIMARY KEY(path, sub));
CREATE TABLE IF NOT EXISTS book_places(key TEXT PRIMARY KEY, path TEXT, sub INTEGER, pos REAL, at REAL, speed REAL DEFAULT 1, done INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS book_marks(folder TEXT PRIMARY KEY, book INTEGER);
CREATE TABLE IF NOT EXISTS book_chapters(path TEXT PRIMARY KEY, mtime REAL, data TEXT);
"""

COLUMNS = ("id", "path", "sub", "title", "artist", "album_id", "disc", "track", "duration", "begin", "finish", "codec", "rate", "bits", "channels",
           "bitrate", "lossless", "year", "genre", "composer", "gain", "peak", "album_gain", "album_peak", "lufs", "true_peak", "bpm", "mkey", "rating",
           "fav", "plays", "last", "added", "lyrics", "work", "movement", "conductor", "error", "lyricist", "movement_no", "movements", "tracks",
           "abpm", "akey", "energy", "own_album")


class Row:
    """A song as the window sees it."""
    __slots__ = COLUMNS + ("album", "album_artist", "cover", "color", "grouped")   # grouped: shown in its folder's group of small albums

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


BPM = "coalesce(nullif(s.bpm, 0), s.abpm)"  # as tagged, or else as worked out
KEY = "coalesce(nullif(s.mkey, ''), s.akey)"
_FROM_ANALYSIS = ("UPDATE songs SET (abpm, akey, energy) = (SELECT CASE WHEN x.bpm > 0 THEN round(x.bpm, 2) END, "
                  "CASE WHEN x.key >= 0 THEN rtrim(substr('C C#D EbE F F#G AbA BbB ', x.key * 2 + 1, 2)) || CASE WHEN x.minor THEN 'm' ELSE '' END ELSE '' END, "
                  "round(x.energy, 4) FROM analysis x "
                  "WHERE x.path = songs.path AND x.sub = songs.sub AND x.bpm IS NOT NULL)")
_SELECT = ("SELECT " + ", ".join("s." + c for c in COLUMNS) + ", coalesce(a.title, ''), coalesce(a.artist, ''), coalesce(a.cover, ''), coalesce(a.color, ''), "
           "coalesce(a.key LIKE 'src|%', 0) FROM songs s LEFT JOIN albums a ON a.id = s.album_id ")

_DISC = re.compile(r"^(?:cd|dis[ck]|dvd|lp|side)\s*[-_.#]?\s*(?:\d{1,2}|[a-d])\b.*$", re.I)


def short_rule(least: float) -> str:
    """What's said about the shortest sounds"""
    if not least:
        return "Sounds of any length count."
    secs = f"{least:g} seconds" if least < 120 else f"{least / 60:g} minutes"
    return f"Files shorter than {secs} aren't music here, wherever they are (Settings, Music)."


def place_name(folder: str) -> str:
    """The name of an album made of the songs from one place"""
    f = folder.rstrip("\\")
    if os.path.normcase(f) == os.path.normcase(os.path.expanduser("~")):
        return "Home folder"
    parts = [p for p in f.split("\\") if p]
    name = re.sub(r"^\d{4,}\s+", "", parts[-1]) if parts else f     # an osu! folder's number
    if len(parts) > 1 and fold(name) in PLAIN:
        name = "Steam games" if fold(parts[-2]) == "steamapps" and fold(name) == "common" else f"{parts[-2].rstrip(':')} {name}"
    return name


def album_folder(path: str) -> str:
    """The folder an album is in; its discs may have folders of their own."""
    d = os.path.dirname(path)
    return os.path.dirname(d) if _DISC.match(os.path.basename(d)) else d


def credits_of(s: Song) -> list[tuple[str, str]]:
    """Everyone a song names but its artists, and what they did: wrote it, wrote the words, conducted, played, produced…"""
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    named = [(role, n) for role, text in (("composer", s.composer), ("lyricist", s.lyricist), ("conductor", s.conductor)) if text
             for n in split_artists([text])]
    for role, n in named + list(s.credits):
        k = (role, fold(n))
        if n and k not in seen:
            seen.add(k)
            out.append((role, n))
    return out[:80]


ROLE_NAMES = {"composer": "Composer", "lyricist": "Lyricist", "conductor": "Conductor", "artist": "Artist", "performer": "Performer", "writer": "Writer",
              "arranger": "Arranger", "producer": "Producer", "engineer": "Engineer", "mixer": "Mixer", "remixer": "Remixer"}


def role_name(role: str) -> str:
    """As the window says it: Composer, Piano"""
    return ROLE_NAMES.get(role) or (role[:1].upper() + role[1:])


# Songs that never play by themselves: only when they're chosen. Kept by file, so a rescan or a new name (moved) doesn't lose them
IS_HELD = "EXISTS (SELECT 1 FROM held h WHERE h.path = s.path AND h.sub = s.sub)"
HELD = "NOT " + IS_HELD
# The album of liked songs: every favourite, wherever it's from. An album of its own that no song is in; its cover is drawn
LIKED = -1
LIKED_NAME = "Liked songs"
LIKED_COVER = "@liked"
# 1:1 copies, shown once with the others under them, when it's on: what makes two songs one (Settings, Music)
COPIES = {"on": True, "name": True, "wave": True, "size": True}


def album_where(album: int) -> tuple[str, list]:
    """The songs of an album, as SQL: the liked songs are the favourites"""
    return ("s.fav = 1", []) if album == LIKED else ("s.album_id = ?", [album])


def quality(r) -> tuple:
    """Which copy of a song is the better one: lossless, then more bits, a higher rate, a higher bit rate"""
    return (int(bool(getattr(r, "lossless", 0))), getattr(r, "bits", 0) or 0, getattr(r, "rate", 0) or 0, getattr(r, "bitrate", 0) or 0)


# Songs of the same name by the same artist, as long within SAME seconds
DUPLICATES = ("s.id IN (SELECT d.id FROM songs d JOIN songs e ON e.title_key = d.title_key AND e.artist_key = d.artist_key AND e.id <> d.id "
              f"AND abs(e.duration - d.duration) < {SAME} WHERE d.sound = 0 AND e.sound = 0 AND d.title_key <> '' AND d.artist_key <> '')")
# Albums whose songs' numbers have gaps, or fewer than the files say the disc has. A second disc numbered on from the first (13, 14…) is whole.
MISSING = ("s.own_album IN (SELECT x.own_album FROM songs x JOIN albums o ON o.id = x.own_album WHERE x.track > 0 AND x.sound = 0 "
           "AND o.key NOT LIKE 'none|%' GROUP BY x.own_album, coalesce(x.disc, 0) HAVING max(max(x.track), max(coalesce(x.tracks, 0))) <= 99 "
           "AND count(DISTINCT x.track) < max(max(x.track), max(coalesce(x.tracks, 0))) - "
           "(CASE WHEN coalesce(x.disc, 0) > 1 AND min(x.track) > 1 THEN min(x.track) - 1 ELSE 0 END))")
WORK_ORDER = "a.year, s.album_id, s.own_album, s.disc, s.movement_no, s.track, s.path, s.sub"   # each recording, its movements in order


SEP = "\x1f"    # between a work and its composer, where one value names both


def work_value(work: str, composer: str) -> str:
    return f"{work}{SEP}{composer}"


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


class Heads(dict):
    """The folders shown as another (see Library._heads), and .tops: normcase(the other): [(folder, flat)]"""

    def __init__(self, rows=()):
        super().__init__((k, (p, h, f)) for k, p, h, f in rows)
        self.tops: dict[str, list] = {}
        for p, h, f in self.values():
            self.tops.setdefault(os.path.normcase(h), []).append((p, f))


class Library:
    def __init__(self, file: str, least: float = LEAST, share: float = alike.SHARE, small: int = SMALL):
        """least: seconds a sound file must last to be kept, 0 for any. share: how alike the names of albums and folders that are put
        together must be, 0 for none. small: an album of fewer songs joins the others from where it came from, 0 for never."""
        self.file = str(file)
        self.least, self.share, self.small = float(least or 0), float(share or 0), int(small or 0)
        self.db = self._open()
        r = self.db.execute("SELECT v FROM meta WHERE k='book_rules'").fetchone()
        self.book_rules, self._marks = books.read_rules(r[0] if r else ""), None
        try:
            self._keep_rules()
            self._read_anew()
            if not r:   # a library from before audiobooks: what's a book in it is read again, once
                self.set_book_rules(self.book_rules, True)
        except sqlite3.OperationalError:  # the scanner has it just now: next time
            pass

    def _read_anew(self):
        """Tags a Lyrelight before kept nothing of (works, movements, who played what) are read on the next scan, once."""
        r = self.db.execute("SELECT v FROM meta WHERE k='fields'").fetchone()
        if not r or r[0] != FIELDS:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute("UPDATE files SET mtime = -1")
            self.db.execute("INSERT OR REPLACE INTO meta VALUES('fields', ?)", (FIELDS,))
            self.db.execute("COMMIT")

    def set_rules(self, least: float, share: float, small: int | None = None) -> bool:
        """New rules (see __init__). Says whether files left out before must be read again: fewer are left out now."""
        more = float(least or 0) < self.least if least else bool(self.least)
        self.least, self.share = float(least or 0), float(share or 0)
        if small is not None:
            self.small = int(small or 0)
        self._keep_rules()
        if more:
            self.reread_short()
        return more

    def _keep_rules(self):
        """What's too short leaves; albums and folders are put together anew if the rules aren't those the library was last tidied with."""
        now = json.dumps([self.least, self.share, self.small])
        r = self.db.execute("SELECT v FROM meta WHERE k='rules'").fetchone()
        if self.forget_short() or not r or r[0] != now:
            self.tidy()
            self.db.execute("INSERT OR REPLACE INTO meta VALUES('rules', ?)", (now,))

    def forget_short(self) -> int:
        """Sound files shorter than self.least leave the library (it may have been made before the rule, or with a lower one); how many
        did. Their ratings and plays are kept, for when they come back."""
        c = self.db
        ids = [r[0] for r in c.execute("SELECT id FROM songs WHERE sub = 0 AND duration > 0 AND duration < ?", (self.least,)).fetchall()] if self.least else []
        if ids:
            c.execute("BEGIN IMMEDIATE")
            for i in range(0, len(ids), 500):
                part = ids[i:i + 500]
                marks = ",".join("?" * len(part))
                c.execute(f"INSERT OR REPLACE INTO kept SELECT path, sub, rating, fav, plays, last, added FROM songs WHERE id IN ({marks}) "
                          "AND (rating>0 OR fav>0 OR plays>0)", part)
                for table, col in (("song_artists", "song_id"), ("song_genres", "song_id"), ("credits", "song_id"), ("songs", "id")):
                    c.execute(f"DELETE FROM {table} WHERE {col} IN ({marks})", part)
            c.execute("COMMIT")
        return len(ids)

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
        # own_album: the song's own album. album_id: where it's shown, which is another one when their names are alike. joined: that one.
        for table, col, kind in (("songs", "sound", "INTEGER DEFAULT 0"), ("songs", "own_album", "INTEGER"), ("albums", "joined", "INTEGER DEFAULT 0"),
                                 ("folder_alike", "flat", "INTEGER DEFAULT 0"), ("songs", "lyricist", "TEXT DEFAULT ''"),
                                 ("songs", "movement_no", "INTEGER DEFAULT 0"), ("songs", "movements", "INTEGER DEFAULT 0"), ("songs", "tracks", "INTEGER DEFAULT 0"),
                                 ("songs", "abpm", "REAL"), ("songs", "akey", "TEXT DEFAULT ''"), ("songs", "energy", "REAL")):
            if col not in {r[1] for r in c.execute(f"PRAGMA table_info({table})")}:
                try:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
                except sqlite3.OperationalError:  # the window and the scanner, both at once
                    if col not in {r[1] for r in c.execute(f"PRAGMA table_info({table})")}:
                        raise
                if col == "own_album":
                    c.execute("UPDATE songs SET own_album = album_id WHERE own_album IS NULL")
        c.execute("CREATE INDEX IF NOT EXISTS songs_sounds ON songs(sound, duration) WHERE sound = 1")
        c.execute("CREATE INDEX IF NOT EXISTS songs_own ON songs(own_album)")
        c.execute("CREATE INDEX IF NOT EXISTS songs_work ON songs(work COLLATE NOCASE) WHERE work <> ''")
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

    def _shown(self, own: int, cache: dict) -> int:
        """The album a song of this one is shown in: itself, or the one it's put together with."""
        k = ("shown", own)
        if k not in cache:
            r = self.db.execute("SELECT joined FROM albums WHERE id=?", (own,)).fetchone()
            cache[k] = r[0] if r and r[0] else own
        return cache[k]

    def put(self, songs: list[Song], mtime: float, size: int, now: float, cache: dict, whole: bool = False, inside: bool = False):
        """whole: found on a scan of the whole PC, not in a folder of music. inside: in a program, a game or Windows."""
        for s in songs:
            if self.is_book(s):
                self._put_book(s, mtime, size, now)
                continue
            self.db.execute("DELETE FROM books WHERE path=? AND sub=?", (s.path, s.sub))
            sound = whole and not s.album and not s.sub and (0 < s.duration < SHORT or inside and not (s.artist and s.duration))
            old = self.db.execute("SELECT id, rating, fav, plays, last, added FROM songs WHERE path=? AND sub=?", (s.path, s.sub)).fetchone()
            kept = old[1:] if old else self.db.execute("SELECT rating, fav, plays, last, added FROM kept WHERE path=? AND sub=?", (s.path, s.sub)).fetchone()
            rating, fav, plays, last, added = kept or (s.rating, 0, 0, 0, now)
            own = None if sound else self._album(s, cache)
            album = None if own is None else self._shown(own, cache)
            artist = s.artist or ""
            people = credits_of(s)
            search = fold(" ".join((s.title, artist, s.album, s.albumartist, s.composer, " ".join(s.genres), os.path.basename(s.path), s.work,
                                    " ".join(dict.fromkeys(n for _r, n in people)))))
            vals = (s.path, s.sub, os.path.dirname(s.path), mtime, size, s.title, artist, album, s.disc, s.track, s.duration, s.begin, s.end, s.codec, s.rate,
                    s.bits, s.channels, s.bitrate, int(s.codec in LOSSLESS), s.year, "; ".join(s.genres), s.composer, s.work, s.movement, s.conductor,
                    s.gain, s.peak, s.album_gain, s.album_peak, s.bpm, s.key, rating or 0, fav or 0, plays or 0, last or 0, added or now,
                    int(bool(s.lyrics)), sort_key(s.title), fold(s.sort) if s.sort else sort_key(artist), search, s.error, int(sound), own,
                    s.lyricist, s.movement_no, s.movements, s.tracks)
            names = ("path, sub, folder, mtime, size, title, artist, album_id, disc, track, duration, begin, finish, codec, rate, bits, channels, bitrate, "
                     "lossless, year, genre, composer, work, movement, conductor, gain, peak, album_gain, album_peak, bpm, mkey, rating, fav, plays, last, "
                     "added, lyrics, title_key, artist_key, search, error, sound, own_album, lyricist, movement_no, movements, tracks")
            if old:
                sid = old[0]
                self.db.execute(f"UPDATE songs SET ({names})=({','.join('?' * len(vals))}) WHERE id=?", (*vals, sid))
                self.db.execute("DELETE FROM song_artists WHERE song_id=?", (sid,))
                self.db.execute("DELETE FROM song_genres WHERE song_id=?", (sid,))
                self.db.execute("DELETE FROM credits WHERE song_id=?", (sid,))
            else:
                sid = self.db.execute(f"INSERT INTO songs({names}) VALUES({','.join('?' * len(vals))})", vals).lastrowid
                self.db.execute(_FROM_ANALYSIS + " WHERE id=?", (sid,))
            if sound:
                continue
            self.db.executemany("INSERT INTO song_artists VALUES(?,?,?,?)", [(sid, a, fold(a), i) for i, a in enumerate(s.artists)])
            self.db.executemany("INSERT INTO song_genres VALUES(?,?,?)", [(sid, g, fold(g)) for g in s.genres])
            self.db.executemany("INSERT INTO credits VALUES(?,?,?,?)", [(sid, r, n, fold(n)) for r, n in people])

    def drop(self, path: str):
        self.db.execute("INSERT OR REPLACE INTO kept SELECT path, sub, rating, fav, plays, last, added FROM songs WHERE path=? AND (rating>0 OR fav>0 OR plays>0)", (path,))
        for (sid,) in self.db.execute("SELECT id FROM songs WHERE path=?", (path,)).fetchall():
            self.db.execute("DELETE FROM song_artists WHERE song_id=?", (sid,))
            self.db.execute("DELETE FROM song_genres WHERE song_id=?", (sid,))
            self.db.execute("DELETE FROM credits WHERE song_id=?", (sid,))
        self.db.execute("DELETE FROM songs WHERE path=?", (path,))
        self.db.execute("DELETE FROM files WHERE path=?", (path,))
        self.db.execute("DELETE FROM books WHERE path=?", (path,))
        self.db.execute("DELETE FROM book_chapters WHERE path=?", (path,))

    # ------------------------------------------------------------------ audiobooks (books.py): kept apart from the songs
    def is_book(self, s: Song) -> bool:
        if self._marks is None:
            self._marks = books.marks(self.db)
        return books.is_book(s, self.book_rules, self._marks)

    def _put_book(self, s: Song, mtime: float, size: int, now: float):
        """A part of an audiobook: out of the songs (what was done with it as a song is kept, for if it goes back), into the books"""
        c = self.db
        old = c.execute("SELECT id FROM songs WHERE path=? AND sub=?", (s.path, s.sub)).fetchone()
        if old:
            c.execute("INSERT OR REPLACE INTO kept SELECT path, sub, rating, fav, plays, last, added FROM songs WHERE id=? "
                      "AND (rating>0 OR fav>0 OR plays>0)", (old[0],))
            for table, col in (("song_artists", "song_id"), ("song_genres", "song_id"), ("credits", "song_id"), ("songs", "id")):
                c.execute(f"DELETE FROM {table} WHERE {col}=?", (old[0],))
        was = c.execute("SELECT added FROM books WHERE path=? AND sub=?", (s.path, s.sub)).fetchone()
        author = s.albumartist or s.artist or ""
        c.execute("INSERT OR REPLACE INTO books VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (s.path, s.sub, os.path.dirname(s.path), mtime, size, s.title, author, s.album, s.composer if s.composer != author else "",
                   "; ".join(s.genres), s.track, s.disc, s.duration, s.year, s.begin, s.end, s.codec, s.rate, s.bits, s.channels, s.bitrate, was[0] if was else now))

    def drop_books(self, path: str, keep: list[int]):
        """The parts of a file that aren't among `keep` any more (its CUE sheet changed)"""
        for (sub,) in self.db.execute("SELECT sub FROM books WHERE path=?", (path,)).fetchall():
            if sub not in keep:
                self.db.execute("DELETE FROM books WHERE path=? AND sub=?", (path, sub))

    def set_book_rules(self, rules: dict, first: bool = False) -> int:
        """New rules for what's an audiobook. What they make a book, or not one any more, is read again on the next scan: how many files."""
        old, self.book_rules = self.book_rules, dict(rules)
        c = self.db
        c.execute("BEGIN IMMEDIATE")
        try:
            c.execute("INSERT OR REPLACE INTO meta VALUES('book_rules', ?)", (books.rules_text(self.book_rules),))
            n = 0
            if first or any(old.get(k) != self.book_rules.get(k) for k, _t, _on in books.RULES):
                n = self._restate_books()
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
        return n

    def set_book_mark(self, folder: str, book: bool | None) -> int:
        """A folder's files as audiobooks (True), as music (False), or as the rules say (None); read again on the next scan"""
        c = self.db
        c.execute("BEGIN IMMEDIATE")
        try:
            books.mark(c, folder, book)
            self._marks = None
            n = self._restate_books()
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
        return n

    def _restate_books(self) -> int:
        """Files the rules and marks now say otherwise of than where they are: read again on the next scan"""
        from types import SimpleNamespace as NS
        self._marks = books.marks(self.db)
        wrong = set()
        for p, g in self.db.execute("SELECT path, genre FROM songs"):
            if books.is_book(NS(path=p, genres=[x for x in (g or "").split("; ") if x]), self.book_rules, self._marks):
                wrong.add(p)
        for p, g in self.db.execute("SELECT path, genre FROM books"):
            if not books.is_book(NS(path=p, genres=[x for x in (g or "").split("; ") if x]), self.book_rules, self._marks):
                wrong.add(p)
        for p in wrong:
            self.db.execute("UPDATE files SET mtime = -1 WHERE path=?", (p,))
        return len(wrong)

    def book_list(self) -> list[books.Book]:
        return books.books(self.db)

    def book_chapters(self, path: str) -> list[tuple[float, float, str]] | None:
        """The chapters kept for a file of a book, None if they haven't been looked for since it changed"""
        r = self.db.execute("SELECT c.data FROM book_chapters c JOIN books b ON b.path = c.path AND b.sub = 0 "
                            "WHERE c.path=? COLLATE NOCASE AND c.mtime = b.mtime", (path,)).fetchone()
        if not r:
            return None
        try:
            return [(float(a), float(b), str(t)) for a, b, t in json.loads(r[0])]
        except (ValueError, TypeError):
            return None

    def set_book_chapters(self, path: str, found: list[tuple[float, float, str]]):
        r = self.db.execute("SELECT mtime, path FROM books WHERE path=? COLLATE NOCASE AND sub=0", (path,)).fetchone()
        if r:
            self.db.execute("INSERT OR REPLACE INTO book_chapters VALUES(?,?,?)", (r[1], r[0], json.dumps(found)))

    def book_rows(self, book: books.Book) -> list[Row]:
        """A book as the player plays it: a row for each file, or for each chapter of a file that names them (their sub: -1, -2…).
        Their id is -1: they're no songs, and aren't counted as played."""
        out = []
        for p in book.parts:
            ch = self.book_chapters(p.path) if not p.sub else None
            if ch:
                out += [self._book_row(p.path, -(i + 1), book, t, a, b) for i, (a, b, t) in enumerate(ch)]
            else:
                out.append(self._book_row(p.path, p.sub, book, p.title, p.begin, p.finish, p.duration))
        return [r for r in out if r is not None]

    def _book_row(self, path: str, sub: int, book: books.Book | None, title: str, begin: float, finish: float, duration: float = 0.0) -> Row | None:
        r = self.db.execute("SELECT title, author, book, reader, part, disc, duration, year, codec, rate, bits, channels, bitrate FROM books "
                            "WHERE path=? COLLATE NOCASE AND sub=?", (path, max(0, sub))).fetchone()
        if not r:
            return None
        v = {k: None for k in Row.__slots__}
        whole = finish - begin if finish > begin else duration or r[6] or 0
        v.update(id=-1, path=path, sub=sub, title=title or r[0], artist=r[1] or "", album_id=0, disc=r[5] or 0, track=(-sub if sub < 0 else r[4]) or 0,
                 duration=whole, begin=begin or 0.0, finish=finish or 0.0, codec=r[8], rate=r[9], bits=r[10], channels=r[11], bitrate=r[12],
                 lossless=int((r[8] or "") in LOSSLESS), year=r[7] or 0, genre="Audiobook", composer=r[3] or "", rating=0, fav=0, plays=0, last=0,
                 added=0, lyrics=0, album=(book.title if book else r[2]) or r[0] or "", album_artist=r[1] or "", cover="", color="", grouped=0)
        return Row([v[k] for k in Row.__slots__])

    def book_row(self, path: str, sub: int) -> Row | None:
        """A part of a book by where it is (for the queue of the last time)"""
        if sub < 0:
            ch = self.book_chapters(path) or []
            if -sub > len(ch):
                return None
            a, b, t = ch[-sub - 1]
            return self._book_row(path, sub, None, t, a, b)
        r = self.db.execute("SELECT title, begin, finish FROM books WHERE path=? COLLATE NOCASE AND sub=?", (path, sub)).fetchone()
        return self._book_row(path, sub, None, r[0], r[1] or 0.0, r[2] or 0.0) if r else None

    def book_of(self, path: str, sub: int) -> str:
        """The key of the book a file is part of, "" if it's none"""
        r = self.db.execute("SELECT author, book FROM books WHERE path=? COLLATE NOCASE AND sub=?", (path, max(0, sub))).fetchone()
        return books.key_of(r[0] or "", r[1] or "", path) if r else ""

    # ------------------------------------------------------------------ changed by Lyrelight itself: the tag editor
    def moved(self, old: str, new: str):
        """A file has a new name: its plays, rating, playlists, notes and waveform go with it."""
        for table in ("songs", "files", "kept", "held", "playlist_songs", "plays", "waves", "facts", "notes", "analysis", "remaster", "books",
                      "book_chapters", "book_places"):
            self.db.execute(f"UPDATE OR REPLACE {table} SET path=? WHERE path=?", (new, old))
        self._held = None
        self.db.execute("UPDATE songs SET folder=? WHERE path=?", (os.path.dirname(new), new))
        self.db.execute("UPDATE books SET folder=? WHERE path=?", (os.path.dirname(new), new))

    def retag(self, read: dict[str, Song], covers: str = "") -> list[int]:
        """Files' tags, read again (path: Song, from tags.read), put in now without waiting for a scan; what the listener did with them
        stays. covers: the folder of album covers, for theirs to be found anew. Says which albums they're shown in now."""
        now, cache, was = time.time(), {}, set()
        paths = list(read)
        c = self.db
        c.execute("BEGIN IMMEDIATE")
        try:
            for p, s in read.items():
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                if c.execute("SELECT 1 FROM songs WHERE path=? AND sub>0", (p,)).fetchone():   # a cue sheet's songs: the next scan
                    continue
                old = c.execute("SELECT album_id, own_album, duration, codec, rate, bits, channels, bitrate FROM songs WHERE path=? AND sub=0", (p,)).fetchone()
                how = (c.execute("SELECT root FROM files WHERE path=?", (p,)).fetchone() or [""])[0] or ""
                if old:
                    was.update(x for x in old[:2] if x)
                    if s.duration <= 0:       # what FFmpeg said at the scan: the sound hasn't changed
                        s.duration, s.codec, s.rate, s.bits, s.channels, s.bitrate = old[2:]
                self.put([s], st.st_mtime, st.st_size, now, cache, how[:2] in ("pc", "in"), how[:2] == "in")
                if c.execute("UPDATE files SET mtime=?, size=? WHERE path=?", (st.st_mtime, st.st_size, p)).rowcount == 0:
                    c.execute("INSERT INTO files VALUES(?,?,?,?,?)", (p, st.st_mtime, st.st_size, 0, how))
            ids = {r[0] for p in paths for r in c.execute("SELECT DISTINCT own_album FROM songs WHERE path=? AND own_album IS NOT NULL", (p,))}
            for aid in ids | was:
                c.execute("UPDATE albums SET cover='' WHERE id=?", (aid,))
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
        self.tidy()
        shown = {r[0] for p in paths for r in c.execute("SELECT DISTINCT album_id FROM songs WHERE path=? AND album_id IS NOT NULL", (p,))}
        if covers:
            self._find_covers(covers, ids | was | shown)
        return sorted(shown)

    def _find_covers(self, folder: str, ids):
        """The pictures of these albums, as the scanner finds them: in a song of it, else in its folder"""
        from . import tags as tg
        import hashlib
        os.makedirs(folder, exist_ok=True)
        for aid in ids:
            r = self.db.execute("SELECT min(path) FROM songs WHERE album_id=? OR own_album=?", (aid, aid)).fetchone()
            if not r or not r[0]:
                continue
            data = tg.picture(r[0])
            if not data:
                pic = tg.folder_picture(os.path.dirname(r[0])) or tg.folder_picture(album_folder(r[0]))
                try:
                    if pic and os.path.getsize(pic) <= tg.MAX_PICTURE:
                        with open(pic, "rb") as f:
                            data = f.read()
                except OSError:
                    data = None
            if not data:
                self.db.execute("UPDATE albums SET cover='-' WHERE id=?", (aid,))
                continue
            name = hashlib.sha1(data).hexdigest()[:24] + ".img"
            p = os.path.join(folder, name)
            if not os.path.exists(p):
                try:
                    with open(p + ".tmp", "wb") as f:
                        f.write(data)
                    os.replace(p + ".tmp", p)
                except OSError:
                    continue
            self.db.execute("UPDATE albums SET cover=?, color='' WHERE id=?", (name, aid))

    def tidy(self):
        """What albums add up to, after a scan; which albums and folders are put together."""
        c = self.db
        c.execute("BEGIN")
        c.execute("UPDATE songs SET own_album = album_id WHERE own_album IS NULL AND album_id IS NOT NULL")  # written by an older Lyrelight
        c.execute("DELETE FROM albums WHERE key NOT LIKE 'src|%' AND id NOT IN (SELECT DISTINCT own_album FROM songs WHERE own_album IS NOT NULL)")
        for aid, title, artist, comp in c.execute("SELECT id, title, artist, comp FROM albums WHERE key LIKE 'f|%' OR key LIKE 'none|%' OR key LIKE 'id|%'").fetchall():
            if artist:
                continue
            who = c.execute("SELECT artist, count(*) n FROM songs WHERE own_album=? GROUP BY artist_key ORDER BY n DESC LIMIT 2", (aid,)).fetchall()
            name = who[0][0] if len(who) == 1 else VARIOUS if who else ""
            if len(who) > 1:  # one who is on all of them, with guests
                total = c.execute("SELECT count(*) FROM songs WHERE own_album=?", (aid,)).fetchone()[0]
                r = c.execute("SELECT name FROM song_artists JOIN songs ON songs.id=song_id WHERE own_album=? GROUP BY key HAVING count(DISTINCT song_id)>=? ORDER BY count(*) DESC LIMIT 1",
                              (aid, max(2, total * 0.8))).fetchone()
                name = r[0] if r else VARIOUS
            c.execute("UPDATE albums SET artist=?, artist_key=? WHERE id=?", (name, sort_key(name), aid))
        also = self._join(c)
        c.execute("""UPDATE albums SET (count, duration, added, last, year) =
                     (SELECT count(*), sum(duration), max(added), max(last), coalesce(nullif(max(s.year), 0), 0) FROM songs s WHERE s.album_id = albums.id)""")
        c.execute("""UPDATE albums SET genre = coalesce((SELECT g.name FROM song_genres g JOIN songs s ON s.id = g.song_id WHERE s.album_id = albums.id
                     GROUP BY g.key ORDER BY count(*) DESC LIMIT 1), '')""")
        for aid, t, a, g in c.execute("SELECT id, title, artist, genre FROM albums").fetchall():
            c.execute("UPDATE albums SET search=? WHERE id=?", (fold(" ".join([t, a, g] + also.get(aid, []))), aid))
        c.execute("COMMIT")

    def _join(self, c) -> dict[int, list[str]]:
        """Albums whose names (with their artist's) are alike become one, shown as the one with the most songs; so do folders side by side.
        Says which other titles each album that stands for others has."""
        old = {}
        for own, shown in c.execute("SELECT DISTINCT own_album, album_id FROM songs WHERE own_album IS NOT NULL AND album_id <> own_album"):
            old[own] = shown
        c.execute("UPDATE albums SET joined = 0 WHERE joined <> 0")
        c.execute("DELETE FROM folder_alike")
        also: dict[int, list[str]] = {}
        shown: dict[int, int] = {}     # album: the one it's shown as, for those put with another
        rows = c.execute("SELECT id, title, artist FROM albums WHERE key NOT LIKE 'src|%'").fetchall()
        size = dict(c.execute("SELECT own_album, count(*) FROM songs WHERE own_album IS NOT NULL GROUP BY own_album").fetchall())
        if self.share:
            heads = set(old.values())
            for g in alike.groups([alike.album_key(t, a) for _, t, a in rows], self.share):
                ids = [rows[i][0] for i in g]
                was = [x for x in ids if x in heads]  # the one it was shown as stays, as long as it's there
                head = max(was or ids, key=lambda x: (size.get(x, 0), -x))
                shown.update((x, head) for x in ids if x != head)
                also[head] = [rows[i][1] for i in g if rows[i][0] != head]
            places: dict[str, dict[str, str]] = {}
            for (f,) in c.execute("SELECT DISTINCT folder FROM songs"):
                f = f.rstrip("\\")
                places.setdefault(os.path.normcase(os.path.dirname(f)), {}).setdefault(os.path.normcase(f), f)
            for side in places.values():
                if len(side) > 1:
                    fs = sorted(side.values(), key=str.lower)
                    for g in alike.groups([alike.key(os.path.basename(f)) for f in fs], self.share):
                        head = fs[g[0]]
                        c.executemany("INSERT OR REPLACE INTO folder_alike VALUES(?,?,?,0)", [(os.path.normcase(fs[i]), fs[i], head) for i in g[1:]])
        if self.small:
            self._gather(c, rows, size, shown, also)
        c.executemany("UPDATE albums SET joined=? WHERE id=?", [(h, x) for x, h in shown.items()])
        c.execute("DELETE FROM albums WHERE key LIKE 'src|%' AND id NOT IN (SELECT joined FROM albums WHERE joined <> 0)")
        c.execute("UPDATE songs SET album_id = own_album WHERE own_album IS NOT NULL AND album_id IS NOT own_album "
                  "AND own_album NOT IN (SELECT id FROM albums WHERE joined <> 0)")
        c.execute("UPDATE songs SET album_id = (SELECT joined FROM albums WHERE id = songs.own_album) WHERE own_album IN (SELECT id FROM albums WHERE joined <> 0) "
                  "AND album_id IS NOT (SELECT joined FROM albums WHERE id = songs.own_album)")
        return also

    def _gather(self, c, rows, size, shown, also):
        """An album of fewer than self.small songs isn't one of its own: it joins those from the same place. That's the nearest folder
        above it that gathers at least that many such songs (osu!'s Songs folder, a game's soundtrack folder); what nothing gathers
        is Singles. A place whose folders are mostly such albums is shown as one folder, without the folders in it."""
        members: dict[int, list[int]] = {}
        for aid, _t, _a in rows:
            members.setdefault(shown.get(aid, aid), []).append(aid)
        total = {h: sum(size.get(a, 0) for a in ms) for h, ms in members.items()}
        lone = [h for h, n in total.items() if 0 < n < self.small]
        if not lone:
            return
        where = dict(c.execute("SELECT own_album, min(folder) FROM songs WHERE own_album IS NOT NULL GROUP BY own_album").fetchall())
        up: dict[str, tuple[str, list[int]]] = {}
        for h in lone:
            f = min(where.get(a, "") for a in members[h]).rstrip("\\")
            while f and os.path.splitdrive(f)[1].strip("\\"):  # not as far as a drive's top
                up.setdefault(os.path.normcase(f), (f, []))[1].append(h)
                f = os.path.dirname(f)
        taken: dict[int, str] = {}
        for k in sorted(up, key=lambda k: -k.count("\\")):  # the nearest place first
            f, hs = up[k]
            free = [h for h in hs if h not in taken]
            if sum(total[h] for h in free) >= self.small:
                taken.update((h, f) for h in free)
        places: dict[str, list[int]] = {}
        for h in lone:
            places.setdefault(taken.get(h, ""), []).append(h)
        who: dict[int, set] = {}
        for a, key, name in c.execute("SELECT own_album, artist_key, artist FROM songs WHERE own_album IS NOT NULL"):
            who.setdefault(a, set()).add((key or "", name or ""))
        titles = {aid: t for aid, t, _a in rows}
        folders: dict[str, set] = {}
        for f, a in c.execute("SELECT DISTINCT folder, own_album FROM songs"):
            folders.setdefault(os.path.normcase(f.rstrip("\\")), (f.rstrip("\\"), set()))[1].add(a)
        for f, hs in places.items():
            key = "src|" + (os.path.normcase(f) if f else "*")
            title = place_name(f) if f else SINGLES
            ids = [a for h in hs for a in members[h]]
            names = {n for a in ids for n in who.get(a, ())}
            artist = next(iter(names))[1] if len({k for k, _ in names}) == 1 else VARIOUS
            r = c.execute("SELECT id FROM albums WHERE key=?", (key,)).fetchone()
            if r:
                sid = r[0]
                c.execute("UPDATE albums SET title=?, title_key=?, artist=?, artist_key=?, comp=? WHERE id=?",
                          (title, sort_key(title), artist, sort_key(artist), int(artist == VARIOUS), sid))
            else:
                sid = c.execute("INSERT INTO albums(key, title, artist, year, comp, title_key, artist_key) VALUES(?,?,?,0,?,?,?)",
                                (key, title, artist, int(artist == VARIOUS), sort_key(title), sort_key(artist))).lastrowid
            shown.update((a, sid) for a in ids)
            also[sid] = [titles[a] for a in ids][:3000]
            if not f:
                continue
            inside = {k: v for k, v in folders.items() if k.startswith(os.path.normcase(f) + "\\")}
            gone = {k for k, (_p, albums) in inside.items() if all(shown.get(a) == sid for a in albums if a is not None)}
            kids: dict[str, bool] = {}   # the folders right in it: whether all in them joined it
            for k in inside:
                rest = k[len(f) + 1:]
                kid = k[:len(f) + 1 + rest.index("\\")] if "\\" in rest else k
                kids[kid] = kids.get(kid, True) and k in gone
            flat = sum(kids.values()) * 2 >= len(kids)
            c.executemany("INSERT OR REPLACE INTO folder_alike VALUES(?,?,?,1)", [(k, p, f) for k, (p, _a) in inside.items() if flat or k in gone])

    def reread_titled(self):
        """The songs whose titles may name their work are read again on the next scan: works from titles was switched on or off."""
        self.db.execute("UPDATE files SET mtime = -1 WHERE path IN (SELECT path FROM songs WHERE composer <> '' AND title LIKE '%: %')")

    def reread_short(self):
        """The files that had nothing long enough in them are read again on the next scan: there may be less to leave out now."""
        self.db.execute("DELETE FROM files WHERE path NOT IN (SELECT path FROM songs) AND path NOT IN (SELECT path FROM books)")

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
        """A song, or a part of an audiobook"""
        r = self.db.execute(_SELECT + "WHERE s.path=? COLLATE NOCASE AND s.sub=?", (path, sub)).fetchone() if sub >= 0 else None
        return Row(r) if r else self.book_row(path, sub)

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
        parts.append("joined = 0")  # put together with another, it's shown as that one
        o = {"added": "added DESC, title_key", "title": "title_key, artist_key", "artist": "artist_key, year, title_key", "year": "year DESC, title_key",
             "played": "last DESC, title_key", "random": "random()"}.get(order, "title_key")
        return self.db.execute("SELECT id, title, artist, year, cover, count, duration, genre, color FROM albums" + (" WHERE " + " AND ".join(parts) if parts else "") + " ORDER BY " + o, vals).fetchall()

    def album_songs(self, album: int) -> list[Row]:
        if album == LIKED:
            return self.songs("s.fav = 1", (), ORDERS["artist"])
        return self.songs("s.album_id=?", (album,), IN_ALBUM)

    def liked(self, where: str = "", args=(), text: str = "") -> tuple | None:
        """The album of liked songs as albums() gives an album, of the favourites among those where says; None without any.
        text: what's searched for, which finds it by its name, too."""
        w = " AND ".join(x for x in ("s.fav = 1", where) if x)
        n, d = self.db.execute(f"SELECT count(*), coalesce(sum(s.duration), 0) FROM songs s LEFT JOIN albums a ON a.id = s.album_id WHERE {w}",
                               list(args)).fetchone()
        words = fold(text).split()
        if not n and words and all(x in fold(LIKED_NAME + " favourites liked") for x in words):
            n, d = self.db.execute("SELECT count(*), coalesce(sum(duration), 0) FROM songs WHERE fav = 1").fetchone()
        if not n:
            return None
        return (LIKED, LIKED_NAME, "Your favourites", 0, LIKED_COVER, n, d, "", "#ff7a3d")

    # ------------------------------------------------------------------ songs that never play by themselves
    _held: set | None = None

    def held(self) -> set[tuple[str, int]]:
        """(path as Windows compares it, sub) of every song that plays only when it's chosen"""
        if self._held is None:
            self._held = {(os.path.normcase(p), s or 0) for p, s in self.db.execute("SELECT path, sub FROM held")}
        return self._held

    def is_held(self, row) -> bool:
        h = self.held()
        return bool(h) and (os.path.normcase(row.path), row.sub or 0) in h

    def hold(self, rows, on: bool):
        """Never plays by itself (on), or does again"""
        now = time.time()
        for r in rows:
            if on:
                self.db.execute("INSERT OR REPLACE INTO held VALUES(?,?,?)", (r.path, r.sub or 0, now))
            else:
                self.db.execute("DELETE FROM held WHERE path=? COLLATE NOCASE AND sub=?", (r.path, r.sub or 0))
        self._held = None

    # ------------------------------------------------------------------ 1:1 copies
    copies: dict = COPIES
    _twins: tuple | None = None

    def twins(self) -> tuple[dict[int, int], dict[int, tuple]]:
        """Songs that are here more than once, 1:1, as the rules that are on say: the very same title by the same artist (letter
        case aside), the very same waveform, or the same length and file size. ({id: its group}, {id: its quality}), only for songs
        in a group. Worked out again when the library has changed."""
        c = self.copies
        if not c.get("on") or not any(c.get(k) for k in ("name", "wave", "size")):
            return {}, {}
        stamp = (self.db.total_changes, self.db.execute("PRAGMA data_version").fetchone()[0], tuple(sorted(c.items())))
        if self._twins is not None and self._twins[0] == stamp:
            return self._twins[1]
        parent: dict[int, int] = {}

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def join(ids):
            ids = list(ids)
            for i in ids:
                parent.setdefault(i, i)
            r = find(ids[0])
            for i in ids[1:]:
                parent[find(i)] = r

        if c.get("name"):
            names: dict[tuple, list[int]] = {}
            for i, t, a in self.db.execute("SELECT id, title, artist FROM songs WHERE sound = 0 AND trim(coalesce(title, '')) <> '' "
                                           "AND trim(coalesce(artist, '')) <> ''"):
                names.setdefault((t.strip().casefold(), a.strip().casefold()), []).append(i)
            for ids in names.values():
                if len(ids) > 1:
                    join(ids)
        if c.get("size"):   # a whole file: a cue sheet's songs share theirs
            for (ids,) in self.db.execute("SELECT group_concat(id) FROM songs WHERE sub = 0 AND size > 0 AND duration > 0 "
                                          "GROUP BY size, round(duration, 1) HAVING count(*) > 1"):
                join(int(x) for x in ids.split(","))
        if c.get("wave"):   # not silence, which every broken file has
            for ids, data in self.db.execute("SELECT group_concat(s.id), min(w.data) FROM waves w JOIN songs s ON s.path = w.path AND s.sub = w.sub "
                                             "WHERE length(w.data) > 16 GROUP BY w.data HAVING count(*) > 1"):
                if data and max(data) > 12:
                    join(int(x) for x in ids.split(","))
        group = {i: find(i) for i in parent}
        rank: dict[int, tuple] = {}
        ids = list(group)
        for k in range(0, len(ids), 500):
            part = ids[k:k + 500]
            for i, ll, bits, rate, br in self.db.execute(f"SELECT id, lossless, bits, rate, bitrate FROM songs WHERE id IN ({','.join('?' * len(part))})", part):
                rank[i] = (int(bool(ll)), bits or 0, rate or 0, br or 0)
        self._twins = (stamp, (group, rank))
        return group, rank

    def one_each(self, ids: list[int], keep: int | None = None) -> tuple[list[int], dict[int, list[int]]]:
        """ids with each song that's here more than once in them only once: the best copy (quality), where the first of them was.
        keep: one that stays as it is, whatever copies it has. The same id twice stays twice: someone put it there.
        Says (the ids, {the one shown: the others})."""
        group, rank = self.twins()
        if not group or len(ids) < 2:
            return list(ids), {}
        out: list[int] = []
        first: dict[int, int] = {}
        members: dict[int, list[int]] = {}
        for i in ids:
            g = group.get(i)
            if g is None:
                out.append(i)
            elif g in first:
                if i in members[g]:
                    out.append(i)       # the same song again: someone put it there
                else:
                    members[g].append(i)
            else:
                first[g] = len(out)
                out.append(i)
                members[g] = [i]
        alts: dict[int, list[int]] = {}
        for g, ms in members.items():
            if len(ms) > 1:
                best = keep if keep in ms else max(ms, key=lambda x: rank.get(x, ()))
                out[first[g]] = best
                alts[best] = [x for x in ms if x != best]
        return out, alts

    def one_each_rows(self, rows: list, keep=None) -> list:
        """The same for songs (Rows): keep is one of them"""
        group, _rank = self.twins()
        if not group or len(rows) < 2:
            return list(rows)
        out, first, members = [], {}, {}
        for r in rows:
            g = group.get(r.id)
            if g is None:
                out.append(r)
            elif g in first:
                if all(x.id != r.id for x in members[g]):
                    members[g].append(r)
                else:
                    out.append(r)       # the same song again: someone put it there
            else:
                first[g] = len(out)
                out.append(r)
                members[g] = [r]
        for g, ms in members.items():
            if len(ms) > 1:
                out[first[g]] = keep if any(x is keep for x in ms) else max(ms, key=quality)
        return out

    def artists(self, search: str = "") -> list[tuple]:
        """(name, songs, albums, a cover)"""
        w, v = self._words(search, "x.key")
        return self.db.execute("SELECT min(x.name), count(DISTINCT x.song_id), count(DISTINCT s.album_id), max(coalesce(a.cover, '')) FROM song_artists x JOIN songs s ON s.id = x.song_id "
                               "LEFT JOIN albums a ON a.id = s.album_id " + (f"WHERE {w} " if w else "") + "GROUP BY x.key ORDER BY x.key", v).fetchall()

    def genres(self) -> list[tuple]:
        return self.db.execute("SELECT min(name), count(*) FROM song_genres GROUP BY key ORDER BY key").fetchall()

    def composers(self) -> list[tuple]:
        return self.db.execute("SELECT composer, count(*) FROM songs WHERE composer<>'' AND sound=0 GROUP BY composer COLLATE NOCASE ORDER BY composer COLLATE NOCASE").fetchall()

    def works(self, search: str = "") -> list[tuple]:
        """(work, composer, songs, recordings): by composer, then work"""
        w, v = self._words(search, "search")
        return self.db.execute("SELECT min(work), min(composer), count(*), count(DISTINCT album_id) FROM songs WHERE work <> '' AND sound = 0"
                               + (f" AND {w}" if w else "") + " GROUP BY work COLLATE NOCASE, composer COLLATE NOCASE "
                               "ORDER BY composer = '', min(composer) COLLATE NOCASE, min(work) COLLATE NOCASE", v).fetchall()

    def people(self, search: str = "") -> list[tuple]:
        """(name, songs, what they did: "piano,composer"): everyone a song names but its artists"""
        w, v = self._words(search, "c.key")
        return self.db.execute("SELECT min(c.name), count(DISTINCT c.song_id), group_concat(DISTINCT c.role) FROM credits c JOIN songs s ON s.id = c.song_id "
                               "WHERE s.sound = 0" + (f" AND {w}" if w else "") + " GROUP BY c.key ORDER BY c.key", v).fetchall()

    def roles(self, name: str) -> list[tuple[str, int]]:
        """What someone did, and on how many songs: as an artist, too. The most first."""
        k = fold(name)
        rows = self.db.execute("SELECT c.role, count(DISTINCT c.song_id) FROM credits c JOIN songs s ON s.id = c.song_id WHERE c.key = ? AND s.sound = 0 "
                               "GROUP BY c.role", (k,)).fetchall()
        n = self.db.execute("SELECT count(DISTINCT x.song_id) FROM song_artists x JOIN songs s ON s.id = x.song_id WHERE x.key = ? AND s.sound = 0", (k,)).fetchone()[0]
        return sorted(rows + ([("artist", n)] if n else []), key=lambda x: -x[1])

    def credits(self, sid: int) -> list[tuple[str, str]]:
        """(what they did, who) of a song"""
        return self.db.execute("SELECT role, name FROM credits WHERE song_id = ? ORDER BY rowid", (sid,)).fetchall()

    def missing(self, album: int) -> list[tuple[str, int, list[int]]]:
        """(which of the albums it shows, if it shows several: its title; disc; the numbers that aren't there), as MISSING finds them"""
        got: dict[tuple, set] = {}
        total: dict[tuple, int] = {}
        for own, title, disc, track, tracks in self.db.execute(
                "SELECT s.own_album, o.title, coalesce(s.disc, 0), s.track, coalesce(s.tracks, 0) FROM songs s JOIN albums o ON o.id = s.own_album "
                "WHERE s.album_id = ? AND s.track > 0 AND s.sound = 0 AND o.key NOT LIKE 'none|%'", (album,)):
            k = (own, title or "", disc)
            got.setdefault(k, set()).add(track)
            total[k] = max(total.get(k, 0), tracks)
        several = len({k[0] for k in got}) > 1 or any(k[0] != album for k in got)
        out = []
        for k, have in got.items():
            top = max(max(have), total[k])
            low = min(have) if k[2] > 1 and min(have) > 1 else 1
            gone = [n for n in range(low, top + 1) if n not in have] if top <= 99 else []
            if gone:
                out.append((k[1] if several else "", k[2], gone))
        return sorted(out, key=lambda x: (x[0].casefold(), x[1]))

    def years(self) -> list[tuple]:
        return self.db.execute("SELECT year, count(*) FROM songs WHERE year>0 GROUP BY year ORDER BY year DESC").fetchall()

    def folders(self) -> list[tuple]:
        """(folder, songs right in it). Folders with alike names side by side are one, under the first one's name."""
        rows = self.db.execute("SELECT folder, count(*) FROM songs GROUP BY folder ORDER BY folder COLLATE NOCASE").fetchall()
        heads = self._heads()
        if not heads:
            return rows
        out: dict[str, list] = {}
        for f, n in rows:
            h = self.head_of(f, heads)
            k = os.path.normcase(h)
            if k in out:
                out[k][1] += n
            else:
                out[k] = [h, n]
        return sorted((tuple(v) for v in out.values()), key=lambda r: r[0].lower())

    def _heads(self) -> dict[str, tuple[str, str, int]]:
        """normcase(folder): (the folder as it's written, the folder it's shown as, flat). Not flat: an alike folder beside it, which
        also stands for what's in it. Flat: the place it came from, which its songs joined (that one folder only)."""
        return Heads(self.db.execute("SELECT key, path, head, flat FROM folder_alike"))

    def head_of(self, folder: str, heads: dict | None = None) -> str:
        """The folder this one is shown as: itself, the place its songs joined, or the alike one beside it (or beside a folder it's in)."""
        heads = self._heads() if heads is None else heads
        if not heads:
            return folder
        e = heads.get(os.path.normcase(folder).rstrip("\\"))
        if e is not None and e[2]:
            folder = e[1]
        k = os.path.normcase(folder)
        i = len(k.rstrip("\\"))
        while i > 2:
            h = heads.get(k[:i])
            if h is not None and not h[2]:
                return h[1] + folder[i:]
            i = k.rfind("\\", 0, i)
        return folder

    def _group(self, folder: str, heads: dict) -> list[tuple[str, bool]]:
        """(folder, joined it as a place) for this folder and those it stands for"""
        f = self.head_of(folder, heads)
        out = [(f, False)]
        if os.path.normcase(f) != os.path.normcase(folder) and not os.path.normcase(folder).startswith(os.path.normcase(f.rstrip("\\")) + "\\"):
            out.append((folder, False))
        k = os.path.normcase(f)
        i = len(k.rstrip("\\"))
        while i > 2:
            ms = heads.tops.get(k[:i])
            if ms:
                rest = f[i:]
                # as it's written: SQLite's NOCASE knows only A to Z
                return out + [(p + rest, False) for p, flat in ms if not flat] + [(p, True) for p, flat in ms if flat and not rest.strip("\\")]
            i = k.rfind("\\", 0, i)
        return out

    def folder_group(self, folder: str, heads: dict | None = None) -> list[str]:
        """This folder and the alike ones it stands for, also when it's inside one of them, and the folders whose songs joined it."""
        heads = self._heads() if heads is None else heads
        return [p for p, _flat in self._group(folder, heads)] if heads else [folder]

    def folder_where(self, folder: str, inside: bool = True, heads: dict | None = None) -> tuple[str, list]:
        """SQL for the songs of a folder, with what's in its folders if inside, and with the folders it stands for."""
        heads = self._heads() if heads is None else heads
        group = self._group(str(folder), heads) if heads else [(str(folder), False)]
        if inside:  # those that joined it are in it
            group = [(p, flat) for p, flat in group if not flat]
        parts, args = [f"s.folder COLLATE NOCASE IN ({','.join('?' * len(group))})"], [p for p, _flat in group]
        if inside:
            for p, _flat in group:
                parts.append("s.folder LIKE ? ESCAPE '|'")
                args.append(p.rstrip("\\").replace("%", "|%").replace("_", "|_") + "\\%")
        return "(" + " OR ".join(parts) + ")", args

    def counts(self) -> tuple[int, int, float]:
        s, d = self.db.execute("SELECT count(*), coalesce(sum(duration), 0) FROM songs").fetchone()
        n, short = self.db.execute("SELECT count(*), coalesce(sum(duration), 0) FROM songs WHERE sound = 1").fetchone()
        s, d = s - n, d - short
        return s, self.db.execute("SELECT count(*) FROM albums WHERE joined = 0").fetchone()[0], d

    def sounds(self) -> int:
        return self.db.execute("SELECT count(*) FROM songs WHERE sound = 1").fetchone()[0]

    # ------------------------------------------------------------------ what the listener does
    def rate(self, ids: list[int], stars: int):
        self.db.executemany("UPDATE songs SET rating=? WHERE id=?", [(max(0, min(5, stars)), i) for i in ids])

    def favourite(self, ids: list[int], on: bool):
        self.db.executemany("UPDATE songs SET fav=? WHERE id=?", [(int(on), i) for i in ids])

    def played(self, row: Row, seconds: float) -> int:
        """A song counted as played (the listening diary's row, whose seconds go on growing while it plays)"""
        now = time.time()
        self.db.execute("UPDATE songs SET plays=plays+1, last=? WHERE id=?", (now, row.id))
        self.db.execute("UPDATE albums SET last=? WHERE id=?", (now, row.album_id))
        return int(self.db.execute("INSERT INTO plays VALUES(?,?,?,?)", (row.path, row.sub, now, seconds)).lastrowid or 0)

    def heard(self, play: int, seconds: float):
        """How long a song counted as played was listened to, in the end"""
        self.db.execute("UPDATE plays SET seconds=? WHERE rowid=?", (float(seconds), play))

    def forget_plays(self, start: float, end: float) -> int:
        """The listening diary between two times taken away (the songs' play counts stay)"""
        return self.db.execute("DELETE FROM plays WHERE at >= ? AND at < ?", (start, end)).rowcount

    # ---- notes at a moment of a file, or about a stretch of it (till)
    def notes(self, path: str) -> list[tuple[int, float, float | None, str]]:
        return [tuple(x) for x in self.db.execute("SELECT id, at, till, text FROM notes WHERE path=? ORDER BY at, id", (path,)).fetchall()]

    def add_note(self, path: str, at: float, text: str = "", till: float | None = None) -> int:
        c = self.db.execute("INSERT INTO notes(path, at, till, text, made) VALUES(?,?,?,?,?)", (path, max(0.0, at), till, text, time.time()))
        return int(c.lastrowid)

    def edit_note(self, nid: int, text: str):
        self.db.execute("UPDATE notes SET text=? WHERE id=?", (text, nid))

    def drop_note(self, nid: int):
        self.db.execute("DELETE FROM notes WHERE id=?", (nid,))

    # ------------------------------------------------------------------ what songs are like (analysis.py)
    def traits(self, path: str, sub: int):
        """What was worked out for a song (analysis.Traits), or None; also None when it was tried and couldn't be"""
        from .analysis import VERSION, Traits
        r = self.db.execute("SELECT ver, bpm, conf, clear, period, phase, key, minor, key_conf, down, energy, loud, onset, bright, music_from, "
                            "music_to, length, beats, cut, vec FROM analysis WHERE path=? AND sub=?", (path, sub)).fetchone()
        if not r or r[0] != VERSION or r[1] is None:
            return None
        beats = array.array("f")
        beats.frombytes(r[17] or b"")
        vec = array.array("f")
        vec.frombytes(r[19] or b"")
        t = Traits(*r[1:6], key=r[6], minor=bool(r[7]), key_conf=r[8], down=r[9], energy=r[10], loud=r[11], onset=r[12], bright=r[13],
                   music_from=r[14], music_to=r[15], length=r[16], beats=list(beats), vec=list(vec))
        t.cut = r[18] or 0
        return t

    def set_traits(self, path: str, sub: int, duration: float, t) -> None:
        """Keeps what was worked out (None: it couldn't be, so it isn't tried again until the file changes), and copies its tempo, key
        and energy to the song, where tags don't say them"""
        from .analysis import VERSION, key_name
        if t is None:
            self.db.execute("INSERT OR REPLACE INTO analysis(path, sub, ver, duration, at) VALUES(?,?,?,?,?)", (path, sub, VERSION, duration, time.time()))
            return
        beats, cut = list(t.beats), 0
        if len(beats) > 768:  # the start and the end are what mixing needs; what goes, whole bars of 3 and of 4, so the end's beats
            tail = 512 + (len(beats) - 768) % 12  # keep their place in the bar
            beats, cut = beats[:256] + beats[-tail:], 256
        self.db.execute("INSERT OR REPLACE INTO analysis VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (path, sub, VERSION, duration, t.bpm, t.conf, t.clear, t.period, t.phase, t.key, int(t.minor), t.key_conf, t.down, t.energy,
                         t.loud, t.onset, t.bright, t.music_from, t.music_to, t.length, array.array("f", beats).tobytes(), cut,
                         array.array("f", t.vec).tobytes(), time.time()))
        self.db.execute("UPDATE songs SET abpm=?, akey=?, energy=? WHERE path=? AND sub=?",
                        (round(t.bpm, 2) if t.bpm else None, key_name(t.key, t.minor), round(t.energy, 4), path, sub))

    def worked_out(self, path: str, sub: int) -> bool:
        """Whether the song was worked out (or tried), as this version does it"""
        from .analysis import VERSION
        return self.db.execute("SELECT 1 FROM analysis WHERE path=? AND sub=? AND ver=?", (path, sub, VERSION)).fetchone() is not None

    def unanalysed(self, limit: int = 20) -> list[tuple]:
        """Songs not worked out yet, the most played and newest first: (path, sub, begin, finish, duration)"""
        from .analysis import LIMIT, VERSION
        return self.db.execute(f"SELECT s.path, s.sub, s.begin, s.finish, s.duration FROM songs s LEFT JOIN analysis x ON x.path = s.path AND x.sub = s.sub "
                               f"WHERE {MUSIC} AND s.duration > 0 AND s.duration < ? AND (x.path IS NULL OR x.ver <> ? OR abs(x.duration - s.duration) > 1) "
                               f"ORDER BY s.plays DESC, s.last DESC, s.added DESC LIMIT ?", (LIMIT, VERSION, limit)).fetchall()

    # ------------------------------------------------------------------ what Remaster found (remaster.py)
    def remastered(self, path: str, sub: int) -> dict | None:
        """What Remaster's look at a song found, or None (not looked at yet, or an older look); {} when it couldn't be looked at"""
        from .remaster import VERSION
        r = self.db.execute("SELECT data FROM remaster WHERE path=? AND sub=? AND ver=?", (path, sub, VERSION)).fetchone()
        if r is None:
            return None
        try:
            d = json.loads(r[0] or "{}")
        except ValueError:
            return {}
        return d if isinstance(d, dict) else {}

    def set_remastered(self, path: str, sub: int, duration: float, found: dict | None):
        from .remaster import VERSION
        self.db.execute("INSERT OR REPLACE INTO remaster VALUES(?,?,?,?,?,?)",
                        (path, sub, VERSION, duration, json.dumps(found or {}), time.time()))

    def unremastered(self, limit: int = 20) -> list[tuple]:
        """Songs Remaster hasn't looked at yet, the most played and newest first: (path, sub, begin, finish, duration)"""
        from .remaster import LIMIT, VERSION
        return self.db.execute(f"SELECT s.path, s.sub, s.begin, s.finish, s.duration FROM songs s LEFT JOIN remaster x ON x.path = s.path AND x.sub = s.sub "
                               f"WHERE {MUSIC} AND s.duration > 0 AND s.duration < ? AND (x.path IS NULL OR x.ver <> ?) "
                               f"ORDER BY s.plays DESC, s.last DESC, s.added DESC LIMIT ?", (LIMIT, VERSION, limit)).fetchall()

    def analysed(self) -> tuple[int, int]:
        """(songs worked out, songs)"""
        from .analysis import VERSION
        a = self.db.execute(f"SELECT count(*) FROM songs s JOIN analysis x ON x.path = s.path AND x.sub = s.sub WHERE {MUSIC} AND x.ver = ? "
                            f"AND abs(x.duration - s.duration) <= 1", (VERSION,)).fetchone()[0]
        return a, self.db.execute(f"SELECT count(*) FROM songs s WHERE {MUSIC} AND s.duration > 0").fetchone()[0]

    def likeness(self) -> list[tuple]:
        """Every song worked out: (id, artist_key, album_id, bpm, key, minor, energy, conf, vec bytes)"""
        from .analysis import VERSION
        return self.db.execute(f"SELECT s.id, s.artist_key, s.own_album, x.bpm, x.key, x.minor, x.energy, x.conf, x.vec FROM songs s JOIN analysis x "
                               f"ON x.path = s.path AND x.sub = s.sub WHERE {MUSIC} AND x.ver = ? AND x.bpm IS NOT NULL", (VERSION,)).fetchall()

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
           "folder": ("s.path", "t"), "path": ("s.path", "t"), "year": ("s.year", "n"), "rating": ("s.rating", "n"), "plays": ("s.plays", "n"), "bpm": (BPM, "n"),
           "tempo": (BPM, "n"), "key": (KEY, "t"), "energy": ("s.energy * 100", "n"), "rate": ("s.rate / 1000.0", "n"), "bits": ("s.bits", "n"), "bitrate": ("s.bitrate / 1000.0", "n"), "loudness": ("s.lufs", "n"),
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


_ALBUM_WORD = "s.album_id IN (SELECT id FROM albums WHERE search LIKE ? ESCAPE '\\')"


def word_clause(w: str, words: str = "songs") -> tuple[str, list]:
    """A plain word searched for: in the song's own words, its album's (the name, who made it, the genre), or both"""
    pat = "%" + fold(w).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    if words == "albums":
        return _ALBUM_WORD, [pat]
    if words == "both":
        return f"(s.search LIKE ? ESCAPE '\\' OR {_ALBUM_WORD})", [pat, pat]
    return "s.search LIKE ? ESCAPE '\\'", [pat]


def plain_words(text: str, words: str = "songs") -> tuple[str, list]:
    """Every word of a text, each searched for as word_clause does: for a text that isn't a filter"""
    parts, args = [], []
    for w in fold(text).split()[:8]:
        sql, a = word_clause(w, words)
        parts.append(sql)
        args += a
    return " AND ".join(parts), args


def compile_filter(text: str, words: str = "songs") -> tuple[str, list]:
    """SQL for a filter. Words that aren't a filter search everywhere. The SQL is made of fixed pieces only; every value is a parameter.
    words: what a plain word finds: "songs" (a song by its own tags), "both" (or by its album's name), "albums" (only by the album's)"""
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
                        s = f"abs({col} - ?) < 0.051" if "/" in col else f"abs({col} - ?) < 0.5" if col in (BPM, "s.energy * 100") else f"{col} = ?"
                    else:
                        s = f"{col} {op} ?"
                if col in ("s.year", BPM) and ("<" in s or "BETWEEN" in s):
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
        sql, a = word_clause(w, words)
        args += a
        return sql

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


IN_ALBUM = "s.own_album, s.disc, s.track, s.path, s.sub"  # an album put together from alike ones: one after the other
ORDERS = {"added": "s.added DESC, s.album_id, s.own_album, s.disc, s.track", "title": "s.title_key", "artist": "s.artist_key, a.year, a.title_key, s.disc, s.track",
          "album": "a.title_key, s.album_id, s.own_album, s.disc, s.track", "year": "s.year DESC, a.title_key, s.disc, s.track", "played": "s.last DESC", "plays": "s.plays DESC",
          "rating": "s.rating DESC, s.artist_key", "length": "s.duration", "random": "random()"}
