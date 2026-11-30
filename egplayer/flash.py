"""Dims flashing lights. Every picture is measured on a coarse grid; when a large part of it flashes (as WCAG 2.3.1 counts
flashes: opposite changes of a tenth of the brightness range, or of saturated red), pictures are blended into each other
and darkened until it stops. It can't promise anything to someone with photosensitive epilepsy, only lower the strain."""
from __future__ import annotations

import ctypes
import math
import time
from collections import deque
from ctypes import c_int, c_uint, c_void_p

from .glow import BLEND, FB, ONE_MINUS_SRC_ALPHA, RGBA, RGBA16F, RGBA8, SRC_ALPHA, TEXTURE_2D, UBYTE, Painter

COLS, ROWS = 16, 9
STEP = 0.1          # a change this large counts (of the full range of relative luminance)
DARK = 0.8          # … if the darker side is below this
AREA = 0.2          # … in this part of the picture
FEW, MANY = 2, 4    # changes within a second: where the dimming starts, and where it's full
BLEND_TIME = 0.5   # seconds the pictures are smeared over at full strength
DIM = 0.35
RELEASE = 1.5       # seconds until it's back to normal

_LINEAR = [((i / 255 + 0.055) / 1.055) ** 2.4 if i > 10 else i / 255 / 12.92 for i in range(256)]


class Detector:
    """Counts opposing changes in every cell of the grid."""

    def __init__(self):
        n = COLS * ROWS
        self._value = [[0.0] * n, [0.0] * n]   # brightness, saturated red: the last extreme
        self._way = [[0] * n, [0] * n]
        self._times = [deque() for _ in range(2 * n)]
        self._started = False
        self.level = 0.0
        self._at = 0.0

    def feed(self, rgba: bytes, now: float) -> float:
        n = COLS * ROWS
        counts = []
        for i in range(n):
            r, g, b = _LINEAR[rgba[4 * i]], _LINEAR[rgba[4 * i + 1]], _LINEAR[rgba[4 * i + 2]]
            total = r + g + b
            red = max(0.0, r - g - b) if total > 0 and r / total >= 0.8 else 0.0
            most = 0
            for k, (v, need) in enumerate(((0.2126 * r + 0.7152 * g + 0.0722 * b, STEP), (red, 0.2))):
                value, way = self._value[k], self._way[k]
                times = self._times[k * n + i]
                if not self._started:
                    value[i] = v
                else:
                    d = v - value[i]
                    if way[i] * d > 0:
                        value[i] = v                      # further the same way
                    elif abs(d) >= need and (k or min(v, value[i]) < DARK):
                        times.append(now)
                        value[i], way[i] = v, 1 if d > 0 else -1
                while times and now - times[0] > 1.0:
                    times.popleft()
                most = max(most, len(times))
            counts.append(most)
        self._started = True
        counts.sort(reverse=True)
        flashes = counts[int(n * AREA)]                   # at least this many in a fifth of the picture
        want = max(0.0, min(1.0, (flashes - FEW) / (MANY - FEW)))
        dt = max(0.0, now - self._at)
        self._at = now
        self.level = max(want, self.level - dt / RELEASE)
        return self.level


_VS = b"""#version 130
out vec2 p;
void main() { vec2 q = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2); p = q; gl_Position = vec4(q * 2.0 - 1.0, 0.0, 1.0); }
"""
_MIX = b"""#version 130
uniform sampler2D t; uniform float a; uniform float m; in vec2 p; out vec4 c;
void main() { c = vec4(texture(t, p).rgb * m, a); }
"""
PACK, STREAM_READ = 0x88EB, 0x88E1


class FlashGuard(Painter):
    def _setup(self):
        before = self._get_int(0x8CA6)
        self._mix = self._program(_MIX)
        self._vao = self._gen("glGenVertexArrays")
        self._steps = [(768, 432), (192, 108), (48, 27), (COLS, ROWS)]
        self._fbs = [self._target(a, b, RGBA8) for a, b in self._steps]
        self._buffers = [self._gen("glGenBuffers") for _ in range(2)]
        for b in self._buffers:
            self._i("glBindBuffer", PACK, b)
            self._f("glBufferData", None, c_uint, ctypes.c_ssize_t, c_void_p, c_uint)(PACK, COLS * ROWS * 4, None, STREAM_READ)
        self._i("glBindBuffer", PACK, 0)
        self._filled = [False, False]
        self._turn = 0
        self._big: list[tuple[int, int]] = []
        self._size = (0, 0)
        self._have = False
        self._last = 0.0
        self.detector = Detector()
        self._i("glBindTexture", TEXTURE_2D, 0)
        self._i("glBindFramebuffer", FB, before)

    @property
    def level(self) -> float:
        return self.detector.level if self.ok else 0.0

    def paint(self, fbo: int, w: int, h: int, now: float | None = None):
        if not self.ok or w < 8 or h < 8:
            return
        now = time.monotonic() if now is None else now
        kept = self._begin()
        src, box = fbo, (0, 0, w, h)
        for (tw, th), (_, fb) in zip(self._steps, self._fbs):
            self._blit(src, fb, box, (0, 0, tw, th))
            src, box = fb, (0, 0, tw, th)
        # measured one picture late, so the processor needn't wait for the graphics card
        pack = self._get_int(0x88ED)
        align = self._get_int(0x0D05)
        self._i("glPixelStorei", 0x0D05, 1)
        self._i("glBindFramebuffer", FB, src)
        self._i("glBindBuffer", PACK, self._buffers[self._turn])
        self._f("glReadPixels", None, c_int, c_int, c_int, c_int, c_uint, c_uint, c_void_p)(0, 0, COLS, ROWS, RGBA, UBYTE, None)
        self._filled[self._turn] = True
        self._turn ^= 1
        if self._filled[self._turn]:
            data = (ctypes.c_ubyte * (COLS * ROWS * 4))()
            self._i("glBindBuffer", PACK, self._buffers[self._turn])
            self._f("glGetBufferSubData", None, c_uint, ctypes.c_ssize_t, ctypes.c_ssize_t, c_void_p)(
                PACK, 0, len(data), ctypes.byref(data))
            self.detector.feed(bytes(data), now)
        self._i("glBindBuffer", PACK, pack)
        self._i("glPixelStorei", 0x0D05, align)
        level = self.detector.level
        if level > 0.01:
            self._soften(fbo, w, h, level, min(0.2, max(0.001, now - self._last)))
        else:
            self._have = False
        self._last = now
        self._end(fbo, kept)

    def _soften(self, fbo: int, w: int, h: int, level: float, dt: float):
        if self._size != (w, h):
            for tex, fb in self._big:
                for name, obj in (("glDeleteTextures", tex), ("glDeleteFramebuffers", fb)):
                    n = c_uint(obj)
                    self._f(name, None, c_int, c_void_p)(1, ctypes.byref(n))
            self._big, self._size, self._have = [self._target(w, h, RGBA8), self._target(w, h, RGBA16F)], (w, h), False
        now, slow = self._big
        self._blit(fbo, now[1], (0, 0, w, h), (0, 0, w, h), smooth=False)
        self._i("glBindVertexArray", self._vao)
        self._i("glUseProgram", self._mix)
        self._i("glViewport", 0, 0, w, h)
        # a little of the new picture into what was shown before
        self._i("glBindFramebuffer", FB, slow[1])
        self._i("glBindTexture", TEXTURE_2D, now[0])
        self._i("glEnable", BLEND)
        self._i("glBlendFunc", SRC_ALPHA, ONE_MINUS_SRC_ALPHA)
        self._u1f(self._mix, b"m", 1.0)
        self._u1f(self._mix, b"a", 1.0 - math.exp(-dt / (BLEND_TIME * level)) if self._have else 1.0)
        self._i("glDrawArrays", 4, 0, 3)
        self._i("glDisable", BLEND)
        self._have = True
        # and that onto the screen, darker
        self._i("glBindFramebuffer", FB, fbo)
        self._i("glBindTexture", TEXTURE_2D, slow[0])
        self._u1f(self._mix, b"m", 1.0 - DIM * level)
        self._u1f(self._mix, b"a", 1.0)
        self._i("glDrawArrays", 4, 0, 3)
