"""The listening diary, kept on this PC only: what was played and when (the plays table: a row for each song heard to its end, to
half of it, or for four minutes, with how long it was listened to), for a day, a week, a month or a year; and the year in review.
Nothing is sent anywhere: no ListenBrainz, no Last.fm. No Qt in here."""
from __future__ import annotations

import calendar
import datetime as dt
import os
from collections import Counter, defaultdict
from dataclasses import dataclass, field

KINDS = ("day", "week", "month", "year")
MONTHS = [calendar.month_name[i] for i in range(1, 13)]
DAYS = [calendar.day_name[i] for i in range(7)]   # Monday first
TOP = 10


def span(kind: str, day: dt.date, week_starts: int = 0) -> tuple[dt.date, dt.date]:
    """The first day of the period `day` is in, and the first day after it"""
    if kind == "day":
        return day, day + dt.timedelta(days=1)
    if kind == "week":
        first = day - dt.timedelta(days=(day.weekday() - week_starts) % 7)
        return first, first + dt.timedelta(days=7)
    if kind == "month":
        first = day.replace(day=1)
        return first, (first.replace(year=first.year + 1, month=1) if first.month == 12 else first.replace(month=first.month + 1))
    first = day.replace(month=1, day=1)
    return first, first.replace(year=first.year + 1)


def step(kind: str, day: dt.date, n: int, week_starts: int = 0) -> dt.date:
    """The same day n periods on (back, n < 0): the first day of that period"""
    a, b = span(kind, day, week_starts)
    if kind in ("day", "week"):
        return a + dt.timedelta(days=(b - a).days * n)
    if kind == "month":
        m = a.year * 12 + a.month - 1 + n
        return dt.date(m // 12, m % 12 + 1, 1)
    return dt.date(a.year + n, 1, 1)


def label(kind: str, day: dt.date, today: dt.date | None = None, week_starts: int = 0) -> str:
    today = today or dt.date.today()
    a, b = span(kind, day, week_starts)
    if kind == "day":
        if a == today:
            return "Today"
        if a == today - dt.timedelta(days=1):
            return "Yesterday"
        return f"{DAYS[a.weekday()]} {a.day} {MONTHS[a.month - 1]} {a.year}"
    if kind == "week":
        last = b - dt.timedelta(days=1)
        if a <= today < b:
            return "This week"
        if a.month == last.month:
            return f"{a.day}–{last.day} {MONTHS[a.month - 1]} {a.year}"
        if a.year == last.year:
            return f"{a.day} {MONTHS[a.month - 1][:3]} – {last.day} {MONTHS[last.month - 1][:3]} {a.year}"
        return f"{a.day} {MONTHS[a.month - 1][:3]} {a.year} – {last.day} {MONTHS[last.month - 1][:3]} {last.year}"
    if kind == "month":
        return f"{MONTHS[a.month - 1]} {a.year}"
    return str(a.year)


def stamp(d: dt.date) -> float:
    """Midnight at the start of a day, here"""
    return dt.datetime(d.year, d.month, d.day).timestamp()


@dataclass
class Play:
    at: float
    seconds: float
    path: str
    sub: int
    song: int | None        # the song's id in the library, None if it's gone
    title: str
    artist: str
    album: str
    album_id: int | None
    album_artist: str


@dataclass
class Summary:
    kind: str
    start: dt.date
    end: dt.date
    label: str
    plays: list[Play] = field(default_factory=list)   # the newest first
    seconds: float = 0.0
    songs: int = 0
    artists: int = 0
    new: list[Play] = field(default_factory=list)       # songs played for the first time ever, the first time
    top_songs: list[tuple[Play, int, float]] = field(default_factory=list)       # (one of its plays, plays, seconds)
    top_artists: list[tuple[str, int, float]] = field(default_factory=list)
    top_albums: list[tuple[str, str, int | None, int, float]] = field(default_factory=list)   # (title, artist, id, plays, seconds)
    top_genres: list[tuple[str, int, float]] = field(default_factory=list)
    by: list[tuple[str, float]] = field(default_factory=list)       # seconds a part: hours of a day, days of a week or month, months
    by_title: str = ""
    hours: list[float] = field(default_factory=lambda: [0.0] * 24)  # seconds by the hour of the day they were played in
    days_with_music: int = 0
    days: int = 0
    longest_run: int = 0                 # days in a row with music
    best_day: tuple[dt.date, float] | None = None

    def __bool__(self):
        return bool(self.plays)


def _chunks(xs: list, n: int = 900):
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


def summary(db, kind: str, day: dt.date, week_starts: int = 0, today: dt.date | None = None) -> Summary:
    """What was listened to in the period `day` is in. db: the library's sqlite connection."""
    a, b = span(kind, day, week_starts)
    s = Summary(kind, a, b, label(kind, day, today, week_starts))
    t0, t1 = stamp(a), stamp(b)
    rows = db.execute("SELECT p.at, p.seconds, p.path, p.sub, s.id, s.title, s.artist, al.title, s.album_id, al.artist "
                      "FROM plays p LEFT JOIN songs s ON s.path = p.path AND s.sub = p.sub LEFT JOIN albums al ON al.id = s.album_id "
                      "WHERE p.at >= ? AND p.at < ? ORDER BY p.at DESC", (t0, t1)).fetchall()
    for at, secs, path, sub, sid, title, artist, album, aid, aartist in rows:
        s.plays.append(Play(at, max(0.0, secs or 0.0), path, sub or 0, sid, title or os.path.splitext(os.path.basename(path))[0],
                            artist or "", album or "", aid, aartist or artist or ""))
    if not s.plays:
        s.days = (min(b, (today or dt.date.today()) + dt.timedelta(days=1)) - a).days if a <= (today or dt.date.today()) else 0
        s.by, s.by_title = _empty_by(kind, a, b)
        return s
    s.seconds = sum(p.seconds for p in s.plays)
    ids = sorted({p.song for p in s.plays if p.song is not None})
    artists: dict[int, list[str]] = defaultdict(list)
    genres: dict[int, list[str]] = defaultdict(list)
    for part in _chunks(ids):
        marks = ",".join("?" * len(part))
        for sid, name in db.execute(f"SELECT song_id, name FROM song_artists WHERE song_id IN ({marks}) ORDER BY song_id, pos", part):
            if name and name not in artists[sid]:
                artists[sid].append(name)
        for sid, name in db.execute(f"SELECT song_id, name FROM song_genres WHERE song_id IN ({marks})", part):
            if name and name not in genres[sid]:
                genres[sid].append(name)
        for sid, g in db.execute(f"SELECT id, genre FROM songs WHERE id IN ({marks})", part):
            if g and not genres[sid]:
                genres[sid] = [x.strip() for x in str(g).replace(";", "/").split("/") if x.strip()][:4]
    # tops: by plays, then by time listened
    songs: dict[tuple[str, int], list] = {}
    by_artist: dict[str, list] = {}
    by_album: dict[tuple, list] = {}
    by_genre: dict[str, list] = {}

    def add(d, key, p, extra=None):
        x = d.get(key)
        if x is None:
            x = d[key] = [p, 0, 0.0] if extra is None else [extra, 0, 0.0]
        x[1] += 1
        x[2] += p.seconds
    for p in s.plays:
        add(songs, (p.path, p.sub), p)
        for name in (artists.get(p.song) or ([p.artist] if p.artist else [])):
            add(by_artist, name.casefold(), p, name)
        if p.album_id:
            add(by_album, p.album_id, p, (p.album, p.album_artist, p.album_id))
        for g in genres.get(p.song) or []:
            add(by_genre, g.casefold(), p, g)

    def best(d):
        return sorted(d.values(), key=lambda x: (-x[1], -x[2]))[:TOP]
    s.top_songs = [(x[0], x[1], x[2]) for x in best(songs)]
    s.top_artists = [(x[0], x[1], x[2]) for x in best(by_artist)]
    s.top_albums = [(x[0][0], x[0][1], x[0][2], x[1], x[2]) for x in best(by_album)]
    s.top_genres = [(x[0], x[1], x[2]) for x in best(by_genre)]
    s.songs, s.artists = len(songs), len(by_artist)
    # played for the first time ever, in this period
    keys = list(songs)
    first: dict[tuple[str, int], float] = {}
    for part in _chunks(keys, 400):
        cond = " OR ".join("(path = ? AND sub = ?)" for _ in part)
        args = [v for k in part for v in k]
        for path, sub, at in db.execute(f"SELECT path, sub, MIN(at) FROM plays WHERE {cond} GROUP BY path, sub", args):
            first[(path, sub or 0)] = at
    s.new = sorted((p for p in s.plays if first.get((p.path, p.sub)) == p.at), key=lambda p: p.at)
    # when
    per_day: Counter = Counter()
    for p in s.plays:
        when = dt.datetime.fromtimestamp(p.at)
        s.hours[when.hour] += p.seconds
        per_day[when.date()] += p.seconds
    s.by, s.by_title = _empty_by(kind, a, b)
    index = {k: i for i, (k, _) in enumerate(s.by)}
    for p in s.plays:
        when = dt.datetime.fromtimestamp(p.at)
        key = (f"{when.hour}" if kind == "day" else DAYS[when.weekday()][:3] if kind == "week" else str(when.day) if kind == "month"
               else MONTHS[when.month - 1][:3])
        i = index.get(key)
        if i is not None:
            s.by[i] = (key, s.by[i][1] + p.seconds)
    today = today or dt.date.today()
    s.days = max(0, (min(b, today + dt.timedelta(days=1)) - a).days)
    s.days_with_music = len(per_day)
    s.best_day = max(per_day.items(), key=lambda kv: kv[1]) if per_day else None
    run = longest = 0
    d = a
    while d < b:
        run = run + 1 if d in per_day else 0
        longest = max(longest, run)
        d += dt.timedelta(days=1)
    s.longest_run = longest
    return s


def _empty_by(kind: str, a: dt.date, b: dt.date) -> tuple[list[tuple[str, float]], str]:
    if kind == "day":
        return [(str(h), 0.0) for h in range(24)], "By the hour"
    if kind == "week":
        return [(DAYS[(a.weekday() + i) % 7][:3], 0.0) for i in range(7)], "Day by day"
    if kind == "month":
        return [(str(i + 1), 0.0) for i in range((b - a).days)], "Day by day"
    return [(m[:3], 0.0) for m in MONTHS], "Month by month"


def clock(seconds: float) -> str:
    """Time listened, in words: 3 h 12 min, 45 min, 2 days 4 h; under a minute, 40 s"""
    if seconds < 59.5:
        return f"{max(0, int(round(seconds)))} s"
    m = int(round(seconds / 60))
    if m < 60:
        return f"{m} min"
    h, m = divmod(m, 60)
    if h < 48:
        return f"{h} h {m} min" if m else f"{h} h"
    d, h = divmod(h, 24)
    return f"{d} days {h} h" if h else f"{d} days"
