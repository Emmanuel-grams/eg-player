"""Where the stage's camera can be, and how it gets from one place to another."""
from __future__ import annotations

import math
import time

from PySide6.QtGui import QQuaternion, QVector3D

from .. import access, saver

TAU = math.tau

# name: every album has one of these, and songs and beats go from one to the next
NAMES = ("Loop", "Low", "From above", "Crane", "Passing by", "Close", "Far", "Looking up", "Tilted", "Spiral", "Long lens", "Into the deep", "Drifting", "Beside a light", "Overhead turn", "Rim")


def shot(kind: int, t: float, p: float, bass: float) -> tuple[tuple, tuple, float, float]:
    """(where it is, what it looks at, how much wider than usual in degrees, how far it leans in degrees); t: seconds since it began"""
    k = kind % len(NAMES)
    c, s = math.cos, math.sin
    if k == 0:
        eye, at, wide = saver.Scene.camera(p, 1.0, False)
        return (eye.x(), eye.y(), eye.z()), (at.x(), at.y(), at.z()), wide, 0.0
    if k == 1:    # low over the pillars, the middle ahead
        a = .9 + t * .075
        return (c(a) * 9.4, 1.75 + .25 * s(t * .3), s(a) * 9.4), (0, 2.6, 0), 6.0, 1.5 * s(t * .2)
    if k == 2:    # straight down, turning
        a = t * .10
        return (c(a) * 1.4, 15.5 + 1.2 * s(t * .16), s(a) * 1.4), (0, 0, 0), 2.0, 0.0
    if k == 3:    # up and down, like on a crane
        a = 2.4 + t * .04
        y = 5.6 - 3.6 * c(t * .22)
        return (c(a) * 10.6, y, s(a) * 10.6), (0, 2.0 + y * .12, 0), 0.0, 0.0
    if k == 4:    # past it, sideways
        x = 8.5 * s(t * .13 + .6)
        return (x, 3.1 + .4 * s(t * .21), 9.2), (x * .25, 2.0, -1.0), 4.0, -2.5 * c(t * .13 + .6)
    if k == 5:    # close to the middle, quick
        a = t * .21
        return (c(a) * 5.4, 4.3 + .5 * s(t * .4), s(a) * 5.4), (0, 1.3, 0), 10.0, 3.0
    if k == 6:    # from far away
        a = 4.0 + t * .03
        return (c(a) * 20.5, 9.2 + .6 * s(t * .15), s(a) * 20.5), (0, .6, 0), -12.0, 0.0
    if k == 7:    # up at the lights
        a = 1.2 - t * .06
        return (c(a) * 8.5, 2.2, s(a) * 8.5), (0, 4.5 + .4 * s(t * .3), 0), 15.0, 0.0
    if k == 8:    # leaning
        a = 5.1 + t * .055
        return (c(a) * 10.2, 4.8, s(a) * 10.2), (0, 2.0, 0), 4.0, 15.0 + 4.0 * s(t * .17)
    if k == 9:    # winding in and out
        u = .5 - .5 * c(t * .14)
        a = t * .16
        r = 12.0 - 8.6 * u
        return (c(a) * r, 3.2 + 7.5 * u, s(a) * r), (0, 1.4 - 1.5 * u, 0), 3.0, 4.0 * s(t * .14)
    if k == 10:   # a long lens through the field
        a = .3 + t * .025
        return (c(a) * 13.0, 3.4, s(a) * 13.0), (c(a + 2.9) * 5.0, 1.6, s(a + 2.9) * 5.0), -20.0, 0.0
    if k == 11:   # over the edge, into the deep
        a = t * .12
        return (c(a) * 3.0, 8.2 + .8 * s(t * .25), s(a) * 3.0), (0, -8.0, 0), 16.0, 6.0 * s(t * .12)
    if k == 12:   # wandering
        return (9.2 * s(t * .11 + 1.0), 4.9 + .8 * s(t * .17), 7.2 * s(t * .22 + .4) + 1.5), (1.2 * s(t * .2), 1.8, 1.2 * c(t * .16)), 5.0, 4.0 * s(t * .11)
    if k == 13:   # with one of the lights
        x, y, z = saver.orb(2, p)
        r = math.hypot(x, z) or 1.0
        return (x + x / r * 3.2 + z / r * 1.0, y + 1.5, z + z / r * 3.2 - x / r * 1.0), (x * .35, y * .6 + .6, z * .35), 8.0, 0.0
    if k == 14:   # high, turning quickly
        a = -t * .17
        return (c(a) * 6.5, 12.0, s(a) * 6.5), (c(a + 1.2) * 1.5, 0, s(a + 1.2) * 1.5), 6.0, -5.0
    a = 3.3 - t * .07                                  # k == 15: along the rim, looking across
    return (c(a) * 14.2, 7.0 + .5 * s(t * .2), s(a) * 14.2), (c(a + .9) * 3.5, 1.0, s(a + .9) * 3.5), 2.0, 5.0


def ease(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * x * (x * (6 * x - 15) + 10)


def _turn(eye, at, lean: float) -> tuple[float, float, float, float]:
    """Which way the camera is turned, as a quaternion."""
    d = QVector3D(eye[0] - at[0], eye[1] - at[1], eye[2] - at[2])
    q = QQuaternion.fromDirection(d, QVector3D(0, 1, 0))
    if lean:
        q = q * QQuaternion.fromAxisAndAngle(0, 0, 1, -lean)
    return q.scalar(), q.x(), q.y(), q.z()


def _dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b))


def _between(a, b, k: float):
    """From one turn to another, evenly. Their signs say which way round: they're kept as they are."""
    d = max(-1.0, min(1.0, _dot(a, b)))
    w = math.acos(d)
    if w < 1e-4:
        r = [x + (y - x) * k for x, y in zip(a, b)]
    elif math.pi - w < 1e-3:
        r = [x * math.cos(k * math.pi) for x in a]
    else:
        s = math.sin(w)
        u, v = math.sin((1 - k) * w) / s, math.sin(k * w) / s
        r = [x * u + y * v for x, y in zip(a, b)]
    n = math.sqrt(_dot(r, r)) or 1.0
    return tuple(x / n for x in r)


class _Layer:
    """One shot, and how it comes in over those before it."""
    __slots__ = ("kind", "began", "at", "takes", "held", "turn")

    def __init__(self, kind: int, now: float, takes: float):
        self.kind, self.began, self.at, self.takes = kind, now, now, takes
        self.held: tuple | None = None     # a picture of what was there, if it doesn't move any more
        self.turn: tuple | None = None     # which way it was turned last, so that it never changes sides


class Director:
    """Takes the camera from one shot to another. Every shot goes on moving while the next one comes in over it, however quickly they
    follow: where the camera is and which way it looks never jumps."""

    def __init__(self, base=None):
        self.base = base             # what's seen when no shot is chosen: a function of (p, calm)
        self.kind = -1 if base is not None else 0
        self._layers = [_Layer(self.kind, time.perf_counter(), 0.0)]
        self._last: tuple | None = None

    def go(self, kind: int, seconds: float = 2.8):
        """kind: -1, back to what's usually seen"""
        if kind < 0 and self.base is None:
            kind = 0
        if kind == self.kind:
            return
        now = time.perf_counter()
        self.kind = kind
        if access.calm() or self._last is None:
            self._layers = [_Layer(kind, now, 0.0)]
            return
        if len(self._layers) > 12:    # very quick clicks: what's underneath stands still
            low = _Layer(self._layers[-1].kind, now, 0.0)
            low.held, low.turn = self._last, self._last[1]
            self._layers = [low]
        new = _Layer(kind, now, seconds)
        eye, q, _ = self._pose(new, .35, 0.0, now, self._last[1])
        far, turn = math.dist(eye, self._last[0]), 2 * math.acos(min(1.0, abs(_dot(q, self._last[1]))))
        new.turn = None
        new.takes = max(seconds, min(5.0, 1.3 + .13 * far + .75 * turn))   # a long way takes its time
        self._layers.append(new)

    def next(self, seconds: float = 3.6):
        self.go((max(0, self.kind) * 5 + 7) % len(NAMES), seconds)

    def _pose(self, l: _Layer, p: float, bass: float, now: float, near) -> tuple:
        if l.held is not None:
            return l.held
        if l.kind < 0:
            e, a, wide = self.base(p, access.calm())
            eye, at, lean = (e.x(), e.y(), e.z()), (a.x(), a.y(), a.z()), 0.0
        else:
            calm = access.calm()
            eye, at, wide, lean = shot(l.kind, 8.0 if calm else now - l.began, .35 if calm else p, bass)
        q = _turn(eye, at, lean)
        ref = l.turn if l.turn is not None else near
        if ref is not None and _dot(q, ref) < 0:
            q = tuple(-x for x in q)
        l.turn = q
        return eye, q, wide

    def pose(self, p: float, bass: float = 0.0) -> tuple[QVector3D, QQuaternion, float]:
        """(where it is, how it's turned, how much wider it sees)"""
        now = time.perf_counter()
        out, done = None, 0
        for n, l in enumerate(self._layers):
            got = self._pose(l, p, bass, now, out[1] if out is not None else None)
            if out is None:
                out = got
                continue
            x = (now - l.at) / l.takes if l.takes > 0 else 1.0
            if x >= 1:
                out, done = got, n
                continue
            k = ease(x)
            a, b = out[0], got[0]
            far = math.hypot(b[0] - a[0], b[2] - a[2])
            bow = math.sin(math.pi * k)
            eye = [u + (v - u) * k for u, v in zip(a, b)]
            eye[1] = eye[1] + min(3.0, .16 * far) * bow       # over the pillars, not through them
            out = (tuple(eye), _between(out[1], got[1], k), out[2] + (got[2] - out[2]) * k + 3.0 * bow)
        self._layers = self._layers[done:]
        self._last = out
        return QVector3D(*out[0]), QQuaternion(*out[1]), out[2]
