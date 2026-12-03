"""AutoMix: one song into the next on the beat, for your own files. From what analysis.py worked out on this PC (each song's beats,
its downbeats, where its music begins and ends), a plan for the sound engine: the going song's last bars overlap the next one's first,
a downbeat of the one on a downbeat of the other; over the few beats before, the going song's speed changes to the next one's tempo
(within what's allowed: the next song is never changed), and it keeps changing as the two go on, so every beat of the one falls on a
beat of the other. Where the beats don't keep steady enough for that, a shorter overlap, or no plan: the usual change."""
from __future__ import annotations

import math
from dataclasses import dataclass

BAR = 4             # beats a bar (what analysis.py takes the downbeats for)
RAMP = 4            # beats of the going song over which its speed changes to the next one's tempo
STEADY = 0.010      # seconds: how far (RMS) the beats worked out may stray from the curve that puts the two together
SKIP = 8            # beats of the next song's beginning that may be left out, to begin on a downbeat
LENGTHS = (8, 16, 32)   # beats the two may overlap (the next song's); shorter than the shortest, too few beats to be sure of them
STRETCHES = (0, 2, 4, 6, 8)   # percent the going song's tempo may change
SMOOTH = 8          # beats on either side that the curve through a song's beats also takes in


@dataclass
class Plan:
    out_at: float       # the going song's time where the next one comes in (its downbeat)
    ramp_from: float    # where its speed begins to change
    speed: float        # its speed from out_at (its seconds a second out; 1: as it is)
    end_at: float       # its time where the overlap ends, by when its speed is speed_end
    speed_end: float
    start: float        # where in the next song it begins (its downbeat)
    length: float       # how long the two overlap (the next song's seconds)
    beats: int          # the next song's beats over that time
    ratio: float        # the going song's beat in the next one's: 1, 2 (half as fast) or 0.5 (twice as fast)
    misfit: float       # the most a beat worked out of the one is from the other's (seconds), where they overlap


def _median(xs: list[float]) -> float:
    s = sorted(xs)
    n = len(s)
    return (s[n // 2] + s[(n - 1) // 2]) / 2 if n else 0.0


def _solve(m: list[list[float]], v: list[float]) -> list[float] | None:
    """Gaussian elimination, for the few unknowns of a fit"""
    n = len(v)
    a = [row[:] + [v[i]] for i, row in enumerate(m)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(a[r][c]))
        if abs(a[p][c]) < 1e-12:
            return None
        a[c], a[p] = a[p], a[c]
        for r in range(n):
            if r != c:
                f = a[r][c] / a[c][c]
                for k in range(c, n + 1):
                    a[r][k] -= f * a[c][k]
    return [a[i][n] / a[i][i] for i in range(n)]


def fit(us: list[float], ts: list[float], degree: int) -> tuple[list[float], float, float] | None:
    """t = c0 + c1 u (+ c2 u²), least squares: the coefficients, the RMS and the largest of what's left over"""
    k = degree + 1
    if len(us) <= k:
        return None
    m = [[sum(u ** (i + j) for u in us) for j in range(k)] for i in range(k)]
    v = [sum(t * u ** i for u, t in zip(us, ts)) for i in range(k)]
    c = _solve(m, v)
    if c is None:
        return None
    res = [t - sum(c[i] * u ** i for i in range(k)) for u, t in zip(us, ts)]
    return c, math.sqrt(sum(r * r for r in res) / len(res)), max(abs(r) for r in res)


def plan(a, b, beats: int = 16, stretch: float = 0.06) -> Plan | None:
    """The change from a to b (analysis.Traits of each), the two overlapping for `beats` of b's, the going song's tempo changed by at
    most `stretch` (0.06: 6 %); None where it can't be on the beat"""
    if a is None or b is None or not a.beats or not b.beats:
        return None
    A, B = list(a.beats), list(b.beats)
    a_from = a.cut if a.cut and len(A) > a.cut else 0     # beats kept apart (the middle of a long song isn't kept): the end's own
    b_to = b.cut if b.cut and len(B) > b.cut else len(B)
    if len(A) - a_from < RAMP + BAR + 2 or b_to < BAR + 2:
        return None
    pa = _median([y - x for x, y in zip(A[-33:], A[-32:])])
    pb = _median([y - x for x, y in zip(B[:33], B[1:34])])
    if pa <= 0 or pb <= 0:
        return None
    ratio = min((1.0, 2.0, 0.5), key=lambda r: abs(math.log(pa / (pb * r))))
    allowed = stretch + 0.003
    if abs(pa / (pb * ratio) - 1) > allowed:
        return None
    # the next one: its first downbeat where its music begins (a few beats of it may go)
    first = next((i for i in range(b_to) if B[i] >= b.music_from - 0.05), None)
    if first is None:
        return None
    ib = next((i for i in range(first, min(b_to, first + SKIP + 1)) if (i - b.down) % BAR == 0), None)
    if ib is None:
        return None
    # the going one: the last beat of its music
    last = max((i for i in range(a_from, len(A)) if A[i] <= a.music_to + 0.5 * pa), default=-1)
    length = beats
    while length >= LENGTHS[0]:
        got = _try(a, A, B, a_from, last, first, ib, b_to, length, ratio, allowed)
        if got is not None:
            return got
        length //= 2
    return None


def _even(X: list[float], i0: int, i1: int, lo: int, hi: int) -> tuple[list[float], float] | None:
    """X[i0..i1] put on a curve (a tempo that may drift) through X[lo..hi], SMOOTH beats wider on either side: a drummer keeps time
    over a few bars, and a beat found some milliseconds early or late is the finding's error, not the music's. The values, and how
    far the beats were off the curve (RMS)."""
    idx = list(range(max(lo, i0 - SMOOTH), min(hi, i1 + SMOOTH) + 1))
    got = fit([float(i - i0) for i in idx], [X[i] for i in idx], 2)
    if got is None:
        return None
    c, rms, _ = got
    return [c[0] + c[1] * k + c[2] * k * k for k in range(i1 - i0 + 1)], rms


def _try(a, A, B, a_from, last, first, ib, b_to, length, ratio, allowed) -> Plan | None:
    if ib + length >= b_to:
        return None
    na = length / ratio
    if na != int(na):
        return None
    na = int(na)
    ja = next((j for j in range(last - na, a_from + RAMP - 1, -1) if (j - a.down) % BAR == 0), None)
    if ja is None or ja + na >= len(A):
        return None
    # each song's beats on a steady curve of its own; the two then put together
    ea = _even(A, ja - RAMP, ja + na, a_from, last)
    eb = _even(B, ib, ib + length, first, b_to - 1)
    if ea is None or eb is None or math.hypot(ea[1], eb[1]) > STEADY:
        return None
    SA, SB = ea[0], eb[0]
    def at_a(j):
        return SA[j - ja + RAMP]
    us, ts, raw = [], [], []
    for k in range(length + 1):
        x = k / ratio
        if x != int(x):
            continue
        us.append(at_a(ja + int(x)) - at_a(ja))
        ts.append(SB[k])
        raw.append((A[ja + int(x)] - at_a(ja), B[ib + k]))
    lin = fit(us, ts, 1)
    if lin is None:
        return None
    c, rms, worst = lin
    curve = fit(us, ts, 2) if len(us) >= 6 else None
    if curve is not None and curve[1] < 0.8 * rms:  # the tempo of one or the other drifts: the speed follows it
        c, rms, worst = curve
    else:
        c = c + [0.0]
    if rms > STEADY:
        return None
    # the beats as they were found, against the plan
    worst = max(abs(t - (c[0] + c[1] * u + c[2] * u * u)) for u, t in raw)
    span = at_a(ja + na) - at_a(ja)
    d0, d1 = c[1], c[1] + 2 * c[2] * span
    if d0 <= 0 or d1 <= 0:
        return None
    v0, v1 = 1 / d0, 1 / d1
    if abs(v0 - 1) > allowed or abs(v1 - 1) > allowed + 0.01:
        return None
    start = c[0]
    if start < 0:
        worst += -start
        start = 0.0
    ramp_from = at_a(ja - RAMP) if abs(v0 - 1) > 1e-4 else at_a(ja)
    return Plan(out_at=at_a(ja), ramp_from=ramp_from, speed=v0, end_at=at_a(ja + na), speed_end=v1, start=start,
                length=max(0.05, SB[length] - start), beats=length, ratio=ratio, misfit=worst)


def album_of(row) -> int:
    """The album a song is heard as part of: the one it's shown in (albums of alike names are one), but its own where that's only
    its folder's group of small albums"""
    own = getattr(row, "own_album", None) or 0
    return own if own and getattr(row, "grouped", False) else (getattr(row, "album_id", None) or 0)


def runs_on(a_row, b_row) -> bool:
    """Whether b follows a on its album (the next track): an album is heard as it was made, not mixed"""
    if a_row is None or b_row is None:
        return False
    if not album_of(a_row) or album_of(a_row) != album_of(b_row):
        return False
    da, ta = a_row.disc or 0, a_row.track or 0
    db_, tb = b_row.disc or 0, b_row.track or 0
    return (da, ta) < (db_, tb) and (db_ == da and tb <= ta + 1 or db_ == da + 1 and tb <= 1)
