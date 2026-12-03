"""Shuffling more than what's shown: every song on this PC; the songs of chosen albums, artists, genres, folders, playlists or
decades; and Surprise me, one song from anywhere. Big shuffles go into the queue a batch at a time, and more are added as it ends,
so every song comes once before any comes again. No Qt in here."""
from __future__ import annotations

import os
import random
import time
from collections import defaultdict
from dataclasses import dataclass

from . import db

KINDS = (("albums", "Albums"), ("artists", "Artists"), ("genres", "Genres"), ("folders", "Folders"), ("playlists", "Playlists"),
         ("decades", "Decades"))
NAMES = {"albums": ("album", "albums"), "artists": ("artist", "artists"), "genres": ("genre", "genres"), "folders": ("folder", "folders"),
         "playlists": ("playlist", "playlists"), "decades": ("decade", "decades")}
FIRST = 2000      # songs put in the queue at the start
MORE = 500        # and each time it comes to its end, while there are more
SURPRISE = (("any", "Any song"), ("week", "Not heard this week"), ("month", "Not heard this month"), ("never", "Never played"))
_LOOSER = {"never": ("never", "month", "week", "any"), "month": ("month", "week", "any"), "week": ("week", "any"), "any": ("any",)}
_DAYS = {"week": 7, "month": 30}


@dataclass
class Choice:
    key: object        # what's kept when it's chosen: an album's id, a name, a folder, a playlist's id, a decade's first year
    name: str
    detail: str
    songs: int
    cover: str = ""    # a cover's name, for albums and artists


def _n(k: int, one: str, many: str = "") -> str:
    return f"{k:,} {one if k == 1 else (many or one + 's')}"


def describe(picks: dict) -> str:
    """3 albums, 1 genre"""
    return ", ".join(_n(len(v), *NAMES[k]) for k, v in picks.items() if v and k in NAMES)


# ---------------------------------------------------------------------- what can be chosen
def choices(lib, kind: str) -> list[Choice]:
    if kind == "albums":
        out = []
        liked = lib.liked()            # the favourites, as an album of their own, first
        if liked is not None:
            out.append(Choice(db.LIKED, db.LIKED_NAME, liked[2], liked[5], db.LIKED_COVER))
        for aid, title, artist, year, cover, count, _dur, _genre, _color in lib.albums(order="artist", where=db.MUSIC):
            out.append(Choice(aid, title or "Unknown album", " · ".join(x for x in (artist or "", str(year) if year else "") if x),
                              count or 0, cover or ""))
        return out
    if kind == "artists":
        return [Choice(name, name, _n(n, "song") + (", " + _n(a, "album") if a > 1 else ""), n, cover or "")
                for name, n, a, cover in lib.artists() if name]
    if kind == "genres":
        return [Choice(name, name, _n(n, "song"), n) for name, n in lib.genres() if name]
    if kind == "folders":
        return _folders(lib)
    if kind == "playlists":
        out = []
        for pid, name, rule in lib.playlists():
            n = len(ids_for(lib, {"playlists": [pid]}))
            out.append(Choice(pid, name or "Playlist", ("Smart playlist · " if rule else "") + _n(n, "song"), n))
        return out
    if kind == "decades":
        per: dict[int, int] = defaultdict(int)
        for year, n in lib.years():
            if year and 1000 <= int(year) <= 2999:
                per[int(year) // 10 * 10] += n
        return [Choice(d, f"{d}s", f"{d}–{d + 9} · {_n(n, 'song')}", n) for d, n in sorted(per.items(), reverse=True)]
    return []


def _folders(lib) -> list[Choice]:
    """Each folder with songs in it, and each folder above them where two or more of them meet (an artist's folder over its
    albums, the folder of music over the artists): with the songs of everything inside them."""
    rows = lib.db.execute(f"SELECT s.folder, count(*) FROM songs s WHERE {db.MUSIC} GROUP BY s.folder").fetchall()
    heads = lib._heads()
    if heads:                                       # alike folders side by side as one, as the Library shows them
        merged: dict[str, list] = {}
        for f, n in rows:
            h = lib.head_of(f, heads)
            merged.setdefault(os.path.normcase(h), [h, 0])[1] += n
        rows = [tuple(v) for v in merged.values()]
    direct = {os.path.normcase(f.rstrip("\\")): (f.rstrip("\\"), n) for f, n in rows}
    under: dict[str, set[str]] = defaultdict(set)   # folder: the folders with songs that are right in it, or under it
    total: dict[str, int] = defaultdict(int)
    shown: dict[str, str] = {}
    for k, (f, n) in direct.items():
        total[k] += n
        shown[k] = f
        parent_k, parent = os.path.dirname(k), os.path.dirname(f)
        child = k
        while parent_k and parent_k != child and len(parent_k) > 3:   # not the drive itself
            under[parent_k].add(child)
            total[parent_k] += n
            shown.setdefault(parent_k, parent)
            child, parent_k, parent = parent_k, os.path.dirname(parent_k), os.path.dirname(parent)
    keep = [k for k in total if k in direct or len(under[k]) >= 2]
    out = []
    for k in sorted(keep, key=lambda k: shown[k].casefold()):
        f = shown[k]
        out.append(Choice(f, os.path.basename(f) or f, f"{os.path.dirname(f)} · {_n(total[k], 'song')}", total[k]))
    return out


# ---------------------------------------------------------------------- the songs of what's chosen
def _chunks(xs: list, n: int = 400):
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


def ids_for(lib, picks: dict) -> list[int]:
    """The songs of everything chosen, each once: by album and track, as they'd be played in order"""
    got: set[int] = set()
    c = lib.db

    def add(sql: str, args):
        got.update(r[0] for r in c.execute("SELECT s.id FROM songs s LEFT JOIN albums a ON a.id = s.album_id WHERE " + sql, list(args)))
    albums = list(picks.get("albums") or [])
    if db.LIKED in albums:
        albums.remove(db.LIKED)
        add("s.fav = 1", ())
    for part in _chunks(albums):
        add(f"{db.MUSIC} AND s.album_id IN ({','.join('?' * len(part))})", part)
    for part in _chunks([db.fold(str(x)) for x in picks.get("artists") or []]):
        add(f"{db.MUSIC} AND EXISTS (SELECT 1 FROM song_artists x WHERE x.song_id = s.id AND x.key IN ({','.join('?' * len(part))}))", part)
    for part in _chunks([db.fold(str(x)) for x in picks.get("genres") or []]):
        add(f"{db.MUSIC} AND EXISTS (SELECT 1 FROM song_genres g WHERE g.song_id = s.id AND g.key IN ({','.join('?' * len(part))}))", part)
    heads = lib._heads() if picks.get("folders") else None
    for f in picks.get("folders") or []:
        sql, args = lib.folder_where(str(f), True, heads)
        add(f"{db.MUSIC} AND {sql}", args)
    rules = {pid: rule for pid, _name, rule in lib.playlists()} if picks.get("playlists") else {}
    for pid in picks.get("playlists") or []:
        rule = rules.get(pid)
        if rule:
            try:
                sql, args = db.compile_filter(db.rule_text(rule)[0])
            except db.FilterError:
                continue
            add(f"{db.MUSIC} AND ({sql})" if sql else db.MUSIC, args)
        elif rule is not None:     # as it was made: what was put in it, short sounds too
            got.update(lib.playlist_ids(pid))
    for d in picks.get("decades") or []:
        add(f"{db.MUSIC} AND s.year >= ? AND s.year < ?", (int(d), int(d) + 10))
    return sorted(got)


def every_song(lib) -> list[int]:
    return lib.ids(f"{db.MUSIC} AND {db.HELD}")


def length(lib, ids: list[int]) -> float:
    total = 0.0
    for part in _chunks(ids, 900):
        total += lib.db.execute(f"SELECT coalesce(sum(duration), 0) FROM songs WHERE id IN ({','.join('?' * len(part))})", part).fetchone()[0]
    return total


# ---------------------------------------------------------------------- taking some, as the shuffle is set
def _facts(lib, ids: list[int]) -> dict[int, tuple[str, int]]:
    """id: (artist, album), the album as automix.album_of tells albums apart"""
    out: dict[int, tuple[str, int]] = {}
    for part in _chunks(ids, 900):
        for i, artist, album, own, grouped, folder in lib.db.execute(
                "SELECT s.id, s.artist_key, s.album_id, s.own_album, coalesce(a.key LIKE 'src|%', 0), s.folder FROM songs s "
                f"LEFT JOIN albums a ON a.id = s.album_id WHERE s.id IN ({','.join('?' * len(part))})", part):
            alb = own if own and grouped else album
            out[i] = (artist or "", alb or hash(folder or ""))   # as automix.album_of: a small album gathered under its folder is its own
    return out


def take(lib, pool: list[int], n: int, balance: str = "songs", rnd: random.Random | None = None) -> list[int]:
    """n of the pool (or all of it), taken as the shuffle is set: songs at random; whole albums; or artists in turns, so one
    with three songs is as likely to come as one with three hundred. What's taken leaves the pool."""
    rnd = rnd or random
    if len(pool) <= n:
        out = list(pool)
        pool.clear()
        return out
    if balance == "songs":
        rnd.shuffle(pool)
        out = pool[-n:]
        del pool[-n:]
        return out
    facts = _facts(lib, pool)
    groups: dict = defaultdict(list)
    for i in pool:
        groups[facts.get(i, ("", 0))[1 if balance == "albums" else 0]].append(i)
    order = list(groups.values())
    rnd.shuffle(order)
    out: list[int] = []
    if balance == "albums":
        for g in order:
            out += g
            if len(out) >= n:
                break
    else:
        for g in order:
            rnd.shuffle(g)
        while len(out) < n and order:
            for g in order:
                out.append(g.pop())
                if len(out) >= n:
                    break
            order = [g for g in order if g]
    gone = set(out)
    pool[:] = [i for i in pool if i not in gone]
    return out


def rows_of(lib, ids: list[int]) -> list:
    got = lib.rows(ids)
    return [got[i] for i in ids if i in got]


# ---------------------------------------------------------------------- Surprise me
def surprise(lib, how: str = "week", avoid: set[int] | None = None, now: float | None = None) -> tuple[object | None, str]:
    """One song from anywhere, and how it was picked ("any", "week", "month", "never"): as asked, or looser where nothing is left
    that way. None: there are no songs. avoid: the one playing, say."""
    now = time.time() if now is None else now
    avoid = {i for i in (avoid or ()) if i}
    skip = f" AND s.id NOT IN ({','.join('?' * len(avoid))})" if avoid else ""
    for way in _LOOSER.get(how, _LOOSER["week"]):      # never a song that plays only when it's chosen
        where, args = f"{db.MUSIC} AND {db.HELD}" + skip, list(avoid)
        if way == "never":
            where += " AND coalesce(s.plays, 0) = 0"
        elif way in _DAYS:
            where += " AND coalesce(s.last, 0) < ?"
            args.append(now - _DAYS[way] * 86400)
        got = lib.songs(where, args, "random()", 1)
        if got:
            return got[0], way
    if avoid:     # only the one that plays
        got = lib.songs(f"{db.MUSIC} AND {db.HELD}", (), "random()", 1)
        if got:
            return got[0], "any"
    return None, ""

