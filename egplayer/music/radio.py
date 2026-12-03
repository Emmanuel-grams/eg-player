"""Song radio from your own music, from what analysis.py worked out on this PC: songs like one or a few (or like them but calmer or
livelier), a path from one song to another, and what the queue goes on with when it ends. No online service: the likeness is the
distance between the numbers each song was given (how it sounds, its tempo, its key, how lively it is), weighed."""
from __future__ import annotations

import array
import ctypes
import math
import random

from . import engine as eng

DIM = eng.BEAT_VEC
TEMPO = 24  # log2(bpm / 120): a tempo twice or half as fast counts as near, so it isn't divided by its spread
ENERGY = 29
# how much each number counts: how it sounds (the cepstrum's means, then their spread), tempo, how clear the beat is, the key on the
# circle of fifths (two numbers), minor, energy, loudness, how much happens, brightness
WEIGHTS = [1.0] * 12 + [0.8] * 12 + [30.0, 0.5, 0.8, 0.8, 0.3, 2.0, 0.5, 1.0, 1.0] + [0.0] * 7
MOODS = {"calmer": -0.22, "livelier": 0.22}
MOOD_STEP = 0.03  # calmer: at least this much less energy than the songs it's like (livelier: more), where there are enough such
LEAST = 8  # songs worked out before radio means anything


class Space:
    """Every song worked out, as points: ids and what's needed to keep artists apart."""

    def __init__(self, rows: list[tuple]):
        """rows from Library.likeness(): (id, artist_key, album, bpm, key, minor, energy, conf, vec bytes)"""
        self.ids: list[int] = []
        self.artist: list[str] = []
        self.album: list[int] = []
        self.energy: list[float] = []
        raw: list[list[float]] = []
        for sid, artist, album, _bpm, _key, _minor, energy, _conf, vec in rows:
            v = array.array("f")
            v.frombytes(vec or b"")
            if len(v) != DIM:
                continue
            self.ids.append(sid)
            self.artist.append(artist or "")
            self.album.append(album or 0)
            self.energy.append(energy or 0.0)
            raw.append(list(v))
        self.at = {sid: i for i, sid in enumerate(self.ids)}
        n = len(raw)
        self.mean = [0.0] * DIM
        self.sd = [1.0] * DIM
        if n:
            for k in range(DIM):
                if k == TEMPO:
                    continue
                m = sum(r[k] for r in raw) / n
                s = math.sqrt(sum((r[k] - m) ** 2 for r in raw) / n)
                self.mean[k], self.sd[k] = m, s if s > 1e-6 else 1.0
        self.vecs = [self.norm(r) for r in raw]
        self._flat = (ctypes.c_float * max(1, n * DIM))(*[x for r in self.vecs for x in r])
        self._w = (ctypes.c_float * DIM)(*WEIGHTS)

    def __len__(self):
        return len(self.ids)

    def norm(self, raw: list[float]) -> list[float]:
        return [raw[k] if k == TEMPO else (raw[k] - self.mean[k]) / self.sd[k] for k in range(DIM)]

    def point(self, sid: int) -> list[float] | None:
        i = self.at.get(sid)
        return list(self.vecs[i]) if i is not None else None

    def between(self, a: list[float], b: list[float], f: float) -> list[float]:
        """A point part of the way from a to b; the tempo the short way round its octaves."""
        out = [x + (y - x) * f for x, y in zip(a, b)]
        d = b[TEMPO] - a[TEMPO]
        d -= round(d)
        out[TEMPO] = a[TEMPO] + d * f
        return out

    def mood(self, p: list[float], mood: str) -> list[float]:
        """The same, but calmer or livelier: more or less energy, a slower or faster tempo"""
        shift = MOODS.get(mood, 0.0)
        q = list(p)
        q[ENERGY] += shift / self.sd[ENERGY]
        q[TEMPO] += shift * 0.35
        return q

    def distances(self, q: list[float]) -> list[float]:
        n = len(self.ids)
        if not n:
            return []
        d = eng.library()
        if d is not None:
            out = (ctypes.c_float * n)()
            d.eg_near(self._flat, n, DIM, (ctypes.c_float * DIM)(*q), self._w, out)
            return list(out)
        res = []
        for v in self.vecs:
            s = 0.0
            for k in range(DIM):
                x = v[k] - q[k]
                if k == TEMPO:
                    x = abs(x) % 1.0
                    x = min(x, 1 - x)
                s += WEIGHTS[k] * x * x
            res.append(math.sqrt(s))
        return res


def pick(space: Space, target: list[float], n: int, avoid: set[int], rnd: random.Random, last_artists: list[str] | None = None,
         wander: float = 1.0) -> list[int]:
    """n songs near a point, the nearest first: each from the few nearest left (not always the nearest, so a radio isn't the same
    each time), an artist not twice within three songs, an album not twice in a row, where there are others near enough"""
    dist = space.distances(target)
    left = sorted((d, i) for i, d in enumerate(dist) if space.ids[i] not in avoid)
    chosen: list[int] = []
    artists = list(last_artists or [])
    albums: list[int] = []
    while left and len(chosen) < n:
        fine = [k for k, (_d, i) in enumerate(left[:40]) if not (space.artist[i] and space.artist[i] in artists[-2:])
                and not (albums and space.album[i] and space.album[i] == albums[-1])]
        window = (fine or list(range(min(len(left), 40))))[:3]
        d0 = left[window[0]][0]
        spread = max(1e-3, (left[window[-1]][0] - d0)) * wander
        weights = [math.exp(-(left[k][0] - d0) / spread) for k in window]
        x = rnd.random() * sum(weights)
        at = 0
        while at < len(window) - 1 and x > weights[at]:
            x -= weights[at]
            at += 1
        _d, i = left.pop(window[at])
        chosen.append(space.ids[i])
        artists.append(space.artist[i])
        albums.append(space.album[i])
    return chosen


def similar(space: Space, seeds: list[int], n: int = 25, mood: str = "", avoid: set[int] | None = None,
            rnd: random.Random | None = None, last_artists: list[str] | None = None) -> list[int]:
    """Songs like these (the middle of them), calmer or livelier when asked"""
    pts = [p for p in (space.point(s) for s in seeds) if p is not None]
    if not pts:
        return []
    q = pts[0]
    for k, p in enumerate(pts[1:], 2):
        q = space.between(q, p, 1 / k)
    avoid = set(avoid or ()) | set(seeds)
    if mood:
        q = space.mood(q, mood)
        e0 = sum(space.energy[space.at[s]] for s in seeds if s in space.at) / max(1, sum(1 for s in seeds if s in space.at))
        sign = -1 if MOODS.get(mood, 0) < 0 else 1
        wrong = {sid for sid, e in zip(space.ids, space.energy) if (e - e0) * sign < MOOD_STEP}
        if len(space) - len(avoid | wrong) >= max(3, n // 3):  # only calmer ones (livelier), if there are enough of them
            avoid |= wrong
    return pick(space, q, n, avoid, rnd or random.Random(), last_artists)


def path(space: Space, a: int, b: int, n: int = 10, rnd: random.Random | None = None) -> list[int]:
    """From one song to another in n steps, each like the one before and a little more like the last"""
    pa, pb = space.point(a), space.point(b)
    if pa is None or pb is None:
        return []
    rnd = rnd or random.Random()
    out, used, artists = [a], {a, b}, [space.artist[space.at[a]]]
    for k in range(1, n + 1):
        got = pick(space, space.between(pa, pb, k / (n + 1)), 1, used, rnd, artists, wander=0.3)
        if not got:
            break
        out += got
        used.add(got[0])
        artists.append(space.artist[space.at[got[0]]])
    return out + [b]
