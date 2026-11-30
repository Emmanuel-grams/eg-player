"""Ambient glow: the film's own colours, softly blurred, in the black bars around it. Drawn with OpenGL right after the
video, on the same surface; nothing is read back to the processor."""
from __future__ import annotations

import ctypes
from ctypes import c_char_p, c_float, c_int, c_uint, c_void_p

TEXTURE_2D, RGBA16F, RGBA8, RGBA, FLOAT, UBYTE = 0x0DE1, 0x881A, 0x8058, 0x1908, 0x1406, 0x1401
LINEAR, CLAMP, MIN, MAG, WRAP_S, WRAP_T = 0x2601, 0x812F, 0x2801, 0x2800, 0x2802, 0x2803
READ_FB, DRAW_FB, FB, COLOR0, COLOR_BIT = 0x8CA8, 0x8CA9, 0x8D40, 0x8CE0, 0x4000
BLEND, SCISSOR, DEPTH, STENCIL, CULL, SRGB = 0x0BE2, 0x0C11, 0x0B71, 0x0B90, 0x0B44, 0x8DB9
SRC_ALPHA, ONE_MINUS_SRC_ALPHA, ONE, ZERO = 0x0302, 0x0303, 1, 0
VERTEX, FRAGMENT, COMPILE, LINK = 0x8B31, 0x8B30, 0x8B81, 0x8B82

_VS = b"""#version 130
out vec2 p;
void main() { vec2 q = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2); p = q; gl_Position = vec4(q * 2.0 - 1.0, 0.0, 1.0); }
"""
_MIX = b"""#version 130
uniform sampler2D t; uniform float a; in vec2 p; out vec4 c;
void main() { c = vec4(texture(t, p).rgb, a); }
"""
# v: the video's rectangle in the window (0..1). Outside it, the colours at the nearest edge, spread more the further out.
_GLOW = b"""#version 130
uniform sampler2D t; uniform vec4 v; uniform float k; uniform float aspect; in vec2 p; out vec4 c;
float rnd(vec2 q) { return fract(sin(dot(q, vec2(12.9898, 78.233))) * 43758.5453); }
void main() {
    vec2 u = (p - v.xy) / v.zw;
    vec2 e = clamp(u, 0.0, 1.0);
    vec2 d = (u - e) * v.zw * vec2(aspect, 1.0);
    float far = length(d);
    vec2 inner = e + (e - u) * 0.55;                    // mirrored a little way into the picture
    vec2 r = vec2(0.030 / aspect, 0.030) + far * vec2(0.42 / aspect, 0.42);
    vec3 s = vec3(0.0); float w = 0.0;
    for (int y = -3; y <= 3; y++) for (int x = -3; x <= 3; x++) {
        vec2 o = vec2(x, y) / 3.0; float g = exp(-2.2 * dot(o, o));
        s += texture(t, clamp(inner + o * r * 2.2, 0.01, 0.99)).rgb * g; w += g;
    }
    s /= w;
    float l = dot(s, vec3(0.2126, 0.7152, 0.0722));
    s = mix(vec3(l), s, 1.35);                          // a touch richer, as dim colours look duller
    s *= k * exp(-5.0 * far);
    c = vec4(max(s, 0.0) + (rnd(p * 971.0) - 0.5) / 255.0, 1.0);
}
"""


class Painter:
    """OpenGL by hand: the few calls needed, and leaving everything as it was."""

    def __init__(self, get_proc):
        self._get = get_proc
        self._fn: dict[str, object] = {}
        self.ok = False
        try:
            self._setup()
            self.ok = True
        except Exception:  # whatever this graphics driver can't do: the video goes on without
            self.ok = False

    def _f(self, name: str, res, *args):
        if name not in self._fn:
            addr = self._get(None, name.encode())
            if not addr:
                raise RuntimeError(name)
            self._fn[name] = ctypes.WINFUNCTYPE(res, *args)(addr)
        return self._fn[name]

    # ---- short names for what's used
    def _i(self, name, *values):
        return self._f(name, None, *([c_int] * len(values)))(*values)

    def _gen(self, name) -> int:
        n = c_uint()
        self._f(name, None, c_int, c_void_p)(1, ctypes.byref(n))
        return n.value

    def _get_int(self, what, n=1):
        buf = (c_int * max(4, n))()
        self._f("glGetIntegerv", None, c_int, c_void_p)(what, ctypes.byref(buf))
        return buf[0] if n == 1 else list(buf[:n])

    def _program(self, fs: bytes) -> int:
        prog = self._f("glCreateProgram", c_uint)()
        for kind, src in ((VERTEX, _VS), (FRAGMENT, fs)):
            sh = self._f("glCreateShader", c_uint, c_uint)(kind)
            self._f("glShaderSource", None, c_uint, c_int, c_void_p, c_void_p)(sh, 1, ctypes.byref(c_char_p(src)), None)
            self._i("glCompileShader", sh)
            ok = c_int()
            self._f("glGetShaderiv", None, c_uint, c_uint, c_void_p)(sh, COMPILE, ctypes.byref(ok))
            if not ok.value:
                log = ctypes.create_string_buffer(800)
                self._f("glGetShaderInfoLog", None, c_uint, c_int, c_void_p, c_void_p)(sh, 800, None, log)
                raise RuntimeError(log.value.decode(errors="replace"))
            self._i("glAttachShader", prog, sh)
        self._i("glLinkProgram", prog)
        ok = c_int()
        self._f("glGetProgramiv", None, c_uint, c_uint, c_void_p)(prog, LINK, ctypes.byref(ok))
        if not ok.value:
            raise RuntimeError("link")
        return prog

    def _loc(self, prog, name) -> int:
        return self._f("glGetUniformLocation", c_int, c_uint, c_char_p)(prog, name)

    def _target(self, w, h, fmt) -> tuple[int, int]:
        tex, fb = self._gen("glGenTextures"), self._gen("glGenFramebuffers")
        self._i("glBindTexture", TEXTURE_2D, tex)
        self._f("glTexImage2D", None, c_int, c_int, c_int, c_int, c_int, c_int, c_int, c_int, c_void_p)(
            TEXTURE_2D, 0, fmt, w, h, 0, RGBA, FLOAT if fmt == RGBA16F else UBYTE, None)
        for k, val in ((MIN, LINEAR), (MAG, LINEAR), (WRAP_S, CLAMP), (WRAP_T, CLAMP)):
            self._i("glTexParameteri", TEXTURE_2D, k, val)
        self._i("glBindFramebuffer", FB, fb)
        self._f("glFramebufferTexture2D", None, c_uint, c_uint, c_uint, c_uint, c_int)(FB, COLOR0, TEXTURE_2D, tex, 0)
        if self._f("glCheckFramebufferStatus", c_uint, c_uint)(FB) != 0x8CD5:
            raise RuntimeError("framebuffer")
        return tex, fb

    def _setup(self):
        raise NotImplementedError

    def _u1f(self, prog, name: bytes, value: float):
        self._f("glUniform1f", None, c_int, c_float)(self._loc(prog, name), value)

    def _blit(self, src: int, dst: int, box, to, smooth=True):
        self._i("glBindFramebuffer", READ_FB, src)
        self._i("glBindFramebuffer", DRAW_FB, dst)
        self._f("glBlitFramebuffer", None, *([c_int] * 8), c_uint, c_uint)(*box, *to, COLOR_BIT, LINEAR if smooth else 0x2600)

    def _begin(self):
        state = {s: self._f("glIsEnabled", c_int, c_uint)(s) for s in (BLEND, SCISSOR, DEPTH, STENCIL, CULL, SRGB)}
        kept = (state, self._get_int(0x0BA2, 4), self._get_int(0x0C10, 4),
                *(self._get_int(k) for k in (0x8B8D, 0x8069, 0x85B5, 0x84E0)))
        for s in state:
            self._i("glDisable", s)
        self._i("glActiveTexture", 0x84C0)
        return kept

    def _end(self, fbo: int, kept):
        state, viewport, scissor, program, texture, vao, unit = kept
        self._i("glBindFramebuffer", FB, fbo)
        self._i("glUseProgram", program)
        self._i("glBindTexture", TEXTURE_2D, texture)
        self._i("glActiveTexture", unit)
        self._i("glBindVertexArray", vao)
        self._i("glViewport", *viewport)
        self._i("glScissor", *scissor)
        for s, on in state.items():
            self._i("glEnable" if on else "glDisable", s)


class Glow(Painter):
    SMALL = (48, 27)
    _fresh = True

    def _setup(self):
        before = self._get_int(0x8CA6)
        self._mix, self._draw = self._program(_MIX), self._program(_GLOW)
        self._vao = self._gen("glGenVertexArrays")
        w, h = self.SMALL
        self._steps = [(w * 12, h * 12), (w * 4, h * 4), (w, h)]
        self._fbs = [self._target(a, b, RGBA8) for a, b in self._steps]
        self._slow = self._target(w, h, RGBA16F)  # follows the film's colours gently
        self._i("glBindTexture", TEXTURE_2D, 0)
        self._i("glBindFramebuffer", FB, before)

    def reset(self):
        self._fresh = True

    def paint(self, fbo: int, width: int, height: int, video: tuple[float, float, float, float], strength: float):
        """video: left, top, width, height in pixels from the top left."""
        x, y, w, h = video
        if not self.ok or w < 8 or h < 8 or (x < 1.5 and y < 1.5 and x + w > width - 1.5 and y + h > height - 1.5):
            return
        x0, x1 = max(0, int(round(x))), min(width, int(round(x + w)))
        top, bottom = max(0, int(round(y))), min(height, int(round(y + h)))
        y0, y1 = height - bottom, height - top  # OpenGL counts from the bottom
        kept = self._begin()
        # the picture, smaller and smaller
        src, box = fbo, (x0, y0, x1, y1)
        for (tw, th), (_, fb) in zip(self._steps, self._fbs):
            self._blit(src, fb, box, (0, 0, tw, th))
            src, box = fb, (0, 0, tw, th)
        # into the slow copy
        self._i("glBindVertexArray", self._vao)
        self._i("glBindFramebuffer", FB, self._slow[1])
        self._i("glViewport", 0, 0, *self.SMALL)
        self._i("glEnable", BLEND)
        self._i("glBlendFunc", SRC_ALPHA, ONE_MINUS_SRC_ALPHA)
        self._i("glUseProgram", self._mix)
        self._i("glBindTexture", TEXTURE_2D, self._fbs[-1][0])
        self._u1f(self._mix, b"a", 1.0 if self._fresh else 0.14)
        self._fresh = False
        self._i("glDrawArrays", 4, 0, 3)
        self._i("glDisable", BLEND)
        # into the bars
        self._i("glBindFramebuffer", FB, fbo)
        self._i("glViewport", 0, 0, width, height)
        self._i("glUseProgram", self._draw)
        self._i("glBindTexture", TEXTURE_2D, self._slow[0])
        self._f("glUniform4f", None, c_int, c_float, c_float, c_float, c_float)(
            self._loc(self._draw, b"v"), x0 / width, y0 / height, (x1 - x0) / width, (y1 - y0) / height)
        self._u1f(self._draw, b"k", 0.85 * strength)
        self._u1f(self._draw, b"aspect", width / height)
        self._i("glEnable", SCISSOR)
        for r in ((0, y1, width, height - y1), (0, 0, width, y0), (0, y0, x0, y1 - y0), (x1, y0, width - x1, y1 - y0)):
            if r[2] > 0 and r[3] > 0:
                self._i("glScissor", *r)
                self._i("glDrawArrays", 4, 0, 3)
        self._end(fbo, kept)
