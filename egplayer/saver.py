"""The screen saver: what's on the screen when nothing plays.

A field of glass pillars that come up out of a bottomless abyss full of fog, seven strings of light in the middle (a lyre's), and
lights that wander between them. Everything is a function of one phase that runs from 0 to 1, so it's a loop without a seam. One tower for each video
watched lately, taller the longer.

In: the picture fades to black, the icon comes together and its name appears, then its playhead becomes the point in the middle
of the field, seen from high above, and the camera comes down into the loop. Out: it goes up again, the lights gather and lead it
down into the abyss, and the player fades in.

The mood is that of a game console starting up around 2000; nothing in here is taken from one.
"""
from __future__ import annotations

import ctypes
import math
import random
import time
from array import array
from ctypes import wintypes

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QMatrix4x4, QPainter, QPainterPath, QPixmap,
                           QRadialGradient, QSurfaceFormat, QVector2D, QVector3D, QVector4D)
from PySide6.QtOpenGL import (QOpenGLBuffer, QOpenGLFramebufferObject, QOpenGLShader, QOpenGLShaderProgram, QOpenGLTexture,
                              QOpenGLVertexArrayObject)
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QApplication, QWidget

from . import access, infront, paths, power

LOOP = 72.0        # seconds
BLACK = 0.85       # the picture fades to black
TITLE = 1.0        # the title begins
SCENE = 3.15       # the title gives way to the scene
ARRIVE = 10.0      # how long the camera takes from high above into the loop
WAKE, SHOWS = 3.0, 2.35  # out: in all, and when the player begins to show
INTRO_OUT, INTRO_OPENS, INTRO_TAKES = 2.30, .40, 1.15  # when the program starts: the title goes, its beam opens, and for how long
RISEN, DIVE = 1.15, 1.35 # ... how long it takes up, and down into the middle
HIGH = 19.0        # how high it goes
TAU = 2 * math.pi

GL_FLOAT, GL_TRIANGLES, GL_DEPTH_TEST, GL_BLEND = 0x1406, 0x0004, 0x0B71, 0x0BE2
GL_ONE, GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA, GL_TEXTURE_2D = 1, 0x0302, 0x0303, 0x0DE1
GL_COLOR_BUFFER_BIT, GL_DEPTH_BUFFER_BIT, GL_CULL_FACE, GL_FRONT, GL_BACK = 0x4000, 0x0100, 0x0B44, 0x0404, 0x0405
GL_SCISSOR_TEST = 0x0C11

# ------------------------------------------------------------------------------------------------ shaders
_BOTH = """
#version 120
uniform float P;
uniform vec3 EYE;
uniform float CLEAR;       // 0 down there, 1 high above: the air is clearer
uniform float WAKING;      // seconds since it was woken, or below 0
uniform float LIT;         // at first only the middle is lit: how far out
uniform vec2 SWELL;        // one strong wave of light: how far out it is, and how strong
uniform float BANDS[16];   // music, the low ones first; nothing of it in the screen saver
uniform float BASS;
const float TAU = 6.28318530718;
"""
_FRAG = """
float hash(vec2 p) {       // without a sine: that one differs between neighbouring cells, which shows as shards
    vec3 q = fract(vec3(p.xyx) * 0.1031);
    q += dot(q, q.yzx + 33.33);
    return fract((q.x + q.y) * q.z);
}
float noise(vec2 p) {
    vec2 i = floor(p), f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), f.x), mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), f.x), f.y);
}
float clouds(vec2 p) { return 0.5 * noise(p) + 0.28 * noise(p * 2.03 + 7.1) + 0.22 * noise(p * 4.1 + 19.7); }
float waves(float r) {     // of light, that go out through the field
    float sum = 0.0;
    for (int i = 0; i < 3; i++) {
        float f = fract(P * 9.0 + float(i) / 3.0), d = r - f * 26.0;
        sum += exp(-d * d * 1.3) * (1.0 - f) * (1.0 - f) * smoothstep(0.0, 0.08, f);
    }
    float d = r - SWELL.x;
    return sum * 0.55 + SWELL.y * exp(-d * d * 1.1);
}
float drift(vec3 p) {
    float a = TAU * P, r = length(p.xz);
    float c = clouds(p.xz * 0.21 + vec2(cos(a), sin(a)) * 1.1 + 3.0);
    float fine = clouds(p.xz * 0.62 + vec2(sin(a), cos(a)) * 0.9 - vec2(0.0, p.y * 0.5));
    float there = smoothstep(0.40, 0.78, c + 0.16 * exp(-(r - 3.0) * (r - 3.0) * 0.9) + 0.15 * exp(-(r - 8.7) * (r - 8.7) * 0.6)
                             + 0.18 * exp(-(r - 13.1) * (r - 13.1) * 0.5) + 0.20 * smoothstep(17.0, 24.0, r));
    float high = 0.55 + 1.15 * fine;
    return there * (1.0 - smoothstep(high * 0.25, high, p.y)) * (0.50 + 0.65 * fine);
}
float lit(float r) { return 1.0 - smoothstep(LIT - 2.6, LIT, r); }
vec3 air(vec3 d) {
    float level = exp(-abs(d.y) * 3.4);
    vec3 c = mix(vec3(0.010, 0.014, 0.040), vec3(0.040, 0.066, 0.165), level);
    vec2 h = d.xz / max(length(d.xz), 0.001);
    float a = TAU * P;
    c += level * vec3(0.085, 0.030, 0.012) * pow(max(dot(h, vec2(cos(a), sin(a))), 0.0), 4.0);
    c += level * vec3(0.040, 0.014, 0.085) * pow(max(dot(h, vec2(cos(a + 2.4), sin(a + 2.4))), 0.0), 3.0);
    return d.y < 0.0 ? c * mix(1.0, 0.35, smoothstep(0.15, 0.8, -d.y)) : c;
}
vec3 finish(vec3 c) {
    c = 1.0 - exp(-c * 1.45);
    return c + (hash(gl_FragCoord.xy * 0.731) - 0.5) / 255.0;
}
"""
_LIT = """
uniform vec3 ORB[7];
uniform vec3 ORBC[7];
"""

SKY_V = """
attribute vec2 a_xy;
varying vec2 v_xy;
void main() { v_xy = a_xy; gl_Position = vec4(a_xy, 0.999, 1.0); }
"""
SKY_F = """
varying vec2 v_xy;
uniform vec3 RIGHT, UP, FWD;
void main() {
    vec3 d = normalize(FWD + v_xy.x * RIGHT + v_xy.y * UP);
    vec3 c = air(d);
    float a = TAU * P;
    vec2 turn = vec2(cos(a), sin(a));
    vec2 q = vec2(d.x * 2.3 + d.z * 1.1, d.z * 2.3 - d.x * 1.1) + vec2(0.0, d.y * 4.5);
    float m = clouds(q + turn * 0.9 + 5.0);
    c += vec3(0.060, 0.092, 0.210) * m * m * m * exp(-abs(d.y) * 1.6);
    gl_FragColor = vec4(finish(c), 1.0);
}
"""

BOX_V = """
attribute vec3 a_pos;
attribute vec3 a_nrm;
attribute vec4 a_face;
attribute vec2 a_id;
uniform mat4 VP;
uniform float RISE;
varying vec3 v_wp, v_n;
varying vec4 v_face;
varying vec2 v_id;
varying float v_band;
void main() {
    float turns = floor(a_id.x * 3.0) + 2.0;
    float grow = smoothstep(a_id.x * 0.62, a_id.x * 0.62 + 0.38, RISE);
    vec3 p = a_pos;
    p.y += 0.20 * sin(TAU * (turns * P + a_id.x * 5.0)) - 11.0 * (1.0 - grow);  // they come up, and then go up and down a little
    int band = int(mod(floor(a_id.x * 61.0), 16.0));
    v_band = BANDS[band];
    p.y += v_band * 1.5 + BASS * 0.20;
    v_wp = p; v_n = a_nrm; v_face = a_face; v_id = a_id;
    gl_Position = VP * vec4(p, 1.0);
}
"""
BOX_F = _LIT + """
varying vec3 v_wp, v_n;
varying vec4 v_face;
varying vec2 v_id;
varying float v_band;
void main() {
    vec3 view = EYE - v_wp;
    float dist = length(view);
    vec3 V = view / dist, N = v_n;
    float tall = clamp(v_wp.y / 7.0, 0.0, 1.0);
    vec3 col = mix(vec3(0.010, 0.015, 0.038), vec3(0.036, 0.056, 0.145), tall) * (0.55 + 0.8 * max(N.y, 0.0));
    vec3 glow = vec3(0.0), sheen = vec3(0.0);
    for (int i = 0; i < 7; i++) {
        vec3 L = ORB[i] - v_wp;
        float d2 = dot(L, L);
        float near = 1.0 / (1.0 + 0.42 * d2 + 0.012 * d2 * d2);
        vec3 l = L / sqrt(d2 + 0.0001);
        glow += ORBC[i] * near * (0.22 + 0.78 * max(dot(N, l), 0.0));
        sheen += ORBC[i] * near * pow(max(dot(reflect(-l, N), V), 0.0), 18.0);
    }
    // inside the glass, and along its edges
    vec2 m = min(v_face.xy, v_face.zw - v_face.xy);
    if (v_face.w > 5.0) {              // the long part that goes down: joints in it
        float row = (v_face.w - v_face.y) * 0.46 + v_id.x * 3.0;
        m.y = min(m.y, min(fract(row), 1.0 - fract(row)) * 2.1);
    }
    float d = min(m.x, m.y);
    float aa = fwidth(d) + 0.0001;
    float edge = 1.0 - smoothstep(0.018, 0.018 + aa * 1.5 + 0.022, d);
    float fres = pow(1.0 - abs(dot(N, V)), 3.0);
    col += glow * 0.95 + sheen * 1.4;
    col += glow * exp(-d * 5.0) * 0.5;
    col += edge * (vec3(0.055, 0.095, 0.230) * (0.45 + 1.3 * tall) + glow * 1.5);
    col += fres * air(reflect(-V, N)) * 0.9;
    // seen from above: a frame on the top, on some of them a small light, and the sky's own light
    float top = max(N.y, 0.0);
    float frame = (1.0 - smoothstep(0.006, 0.006 + aa * 1.6, abs(d - v_face.z * 0.21))) * top;
    col += frame * (vec3(0.030, 0.052, 0.130) * (0.5 + 1.3 * CLEAR) + glow * 0.6);
    float c2 = length(v_face.xy - 0.5 * v_face.zw) / v_face.z, pick = fract(v_id.x * 13.7);
    vec3 lamp = pick < 0.10 ? vec3(1.0, 0.45, 0.18) : pick < 0.20 ? vec3(0.28, 0.50, 1.0) : pick < 0.27 ? vec3(0.60, 0.36, 1.0) : pick < 0.33 ? vec3(0.25, 0.85, 0.95) : vec3(0.0);
    col += lamp * top * (exp(-c2 * c2 * 70.0) * 1.1 + exp(-c2 * c2 * 9.0) * 0.16) * (0.55 + 0.45 * sin(TAU * (floor(v_id.x * 5.0 + 4.0) * P + v_id.x * 11.0)));
    col += CLEAR * top * vec3(0.017, 0.027, 0.066);
    col += v_band * v_band * (edge * vec3(0.30, 0.44, 0.95) + top * vec3(0.05, 0.08, 0.20)) + BASS * edge * vec3(0.16, 0.07, 0.02);
    // the waves
    float r = length(v_wp.xz), w = waves(r);
    col += w * (edge * vec3(0.26, 0.42, 0.95) + frame * vec3(0.16, 0.26, 0.60) + vec3(0.014, 0.024, 0.062) * (1.0 + top));
    // light that climbs through the tower now and then
    float climb = fract(v_wp.y * 0.16 - P * (floor(v_id.x * 4.0) + 3.0) + v_id.x * 7.0);
    col += vec3(0.030, 0.055, 0.130) * smoothstep(0.90, 0.985, climb) * (1.0 - smoothstep(0.985, 1.0, climb)) * (0.4 + edge * 2.0);
    // watched lately: a warm light of its own
    float warm = v_id.y * (0.75 + 0.25 * sin(TAU * (6.0 * P + v_id.x * 9.0)));
    col += vec3(1.0, 0.42, 0.16) * warm * (0.05 + 0.30 * edge + 0.22 * max(N.y, 0.0)) * smoothstep(0.0, 1.4, v_wp.y);
    // down there it's lost in the fog
    float deep = max(-v_wp.y, 0.0);
    vec3 haze = vec3(0.034, 0.050, 0.125) * (0.55 + 0.9 * clouds(v_wp.xz * 0.45 + vec2(deep * 0.4, P * 0.0))) * exp(-deep * 0.13) + glow * 0.30 * exp(-deep * 0.25);
    col = mix(col, haze, 1.0 - exp(-pow(deep * 0.235, 1.3)));
    col = mix(col, vec3(0.040, 0.058, 0.140) + glow * 0.34 + w * vec3(0.020, 0.034, 0.085), clamp(drift(v_wp) * 0.80, 0.0, 0.85) * smoothstep(-2.6, -0.2, v_wp.y));
    float low = exp(-max(v_wp.y, 0.0) * 0.55);
    float fog = 1.0 - exp(-(dist * dist * 0.00085 + dist * 0.022 * low) * (1.0 - 0.80 * CLEAR));
    col = mix(col, air(-V), clamp(fog, 0.0, 1.0));
    gl_FragColor = vec4(finish(col * lit(r)), 1.0);
}
"""

# cubes that float about and turn, some solid, some of glass
CUBE_V = """
attribute vec3 a_at;       // a corner, -1..1
attribute vec3 a_nrm;
attribute vec3 a_cube;     // which one, whether it's of glass, its size
uniform mat4 VP;
varying vec3 v_wp, v_n, v_at, v_ln, v_cube;
void main() {
    float n = a_cube.x, h1 = fract(n * 0.6180), h2 = fract(n * 0.4142 + 0.21), h3 = fract(n * 0.7321 + 0.10), h4 = fract(n * 0.2360 + 0.70);
    float zone = mod(n, 4.0), dir = h4 < 0.5 ? 1.0 : -1.0;
    // over the abyss, over the inner pillars, over the camera's way, among the tall ones
    float r = zone < 0.5 ? 0.5 + 2.0 * h2 : zone < 1.5 ? 3.2 + 5.2 * h2 : zone < 2.5 ? 9.0 + 4.0 * h2 : 13.5 + 9.0 * h2;
    float y = zone < 0.5 ? -4.0 + 9.5 * h3 : zone < 1.5 ? 4.0 + 3.4 * h3 : zone < 2.5 ? 5.8 + 2.6 * h3 : 4.0 + 8.0 * h3;
    r += 0.35 * sin(TAU * (3.0 * P + h1));
    y += 0.55 * sin(TAU * (2.0 * P + h4));
    float a = TAU * (h1 + dir * P * (zone < 0.5 ? 2.0 : 1.0));
    if (WAKING > 0.0) {
        float k = smoothstep(0.75, 2.25, WAKING);
        r *= 1.0 - k; a += 3.0 * k * k; y = mix(y, -5.0, k * k);
    }
    vec3 c = vec3(cos(a) * r, y, sin(a) * r);
    // it turns about an axis of its own, a whole number of times in a round
    vec3 ax = normalize(vec3(h1 - 0.5, h2 - 0.4, h3 - 0.5) + 0.001);
    float an = TAU * (h4 + dir * (3.0 + floor(h2 * 5.0)) * P), ca = cos(an), sa = sin(an);
    float size = a_cube.z * smoothstep(0.7, 2.6, length(EYE - c)) * (1.0 - smoothstep(LIT - 2.2, LIT + 0.2, r)) * (1.0 - smoothstep(1.7, 2.3, WAKING));
    vec3 o = a_at * size;
    o = o * ca + cross(ax, o) * sa + ax * dot(ax, o) * (1.0 - ca);
    v_n = a_nrm * ca + cross(ax, a_nrm) * sa + ax * dot(ax, a_nrm) * (1.0 - ca);
    v_at = a_at; v_ln = a_nrm; v_cube = vec3(n, a_cube.y, size);
    v_wp = c + o;
    gl_Position = VP * vec4(v_wp, 1.0);
}
"""
CUBE_F = _LIT + """
uniform float SHOW;
varying vec3 v_wp, v_n, v_at, v_ln, v_cube;
void main() {
    vec3 view = EYE - v_wp;
    float dist = length(view);
    vec3 V = view / dist, N = normalize(v_n);
    if (dot(N, V) < 0.0) N = -N;
    vec2 f = abs(v_ln.x) > 0.5 ? v_at.yz : abs(v_ln.y) > 0.5 ? v_at.xz : v_at.xy;
    float d = min(1.0 - abs(f.x), 1.0 - abs(f.y)) * v_cube.z;
    float aa = fwidth(d) + 0.0001;
    float edge = 1.0 - smoothstep(0.014, 0.014 + aa * 1.5 + 0.020, d);
    float frame = 1.0 - smoothstep(0.006, 0.006 + aa * 1.6, abs(d - v_cube.z * 0.40));
    float fres = pow(1.0 - max(dot(N, V), 0.0), 3.0);
    vec3 glow = vec3(0.0), sheen = vec3(0.0);
    for (int i = 0; i < 7; i++) {
        vec3 L = ORB[i] - v_wp;
        float d2 = dot(L, L);
        float near = 1.0 / (1.0 + 0.30 * d2 + 0.008 * d2 * d2);
        vec3 l = L / sqrt(d2 + 0.0001);
        glow += ORBC[i] * near * (0.30 + 0.70 * max(dot(N, l), 0.0));
        sheen += ORBC[i] * near * pow(max(dot(reflect(-l, N), V), 0.0), 22.0);
    }
    float h = fract(v_cube.x * 0.618), w = waves(length(v_wp.xz));
    vec3 tone = h < 0.30 ? vec3(0.030, 0.045, 0.120) : h < 0.55 ? vec3(0.050, 0.036, 0.120) : h < 0.80 ? vec3(0.026, 0.062, 0.112) : vec3(0.085, 0.045, 0.040);
    vec3 sky = air(reflect(-V, N)) * 1.5;
    vec3 col = tone * (0.55 + 0.75 * max(N.y, 0.0)) + glow * 0.85 + sheen * 1.6 + fres * sky;
    col += edge * (tone * 2.4 + vec3(0.050, 0.085, 0.200) + glow * 1.3 + w * vec3(0.22, 0.36, 0.85)) + frame * (tone * 0.9 + glow * 0.5);
    float alpha = 1.0;
    if (v_cube.y > 0.5) {          // glass: thin in the middle, thicker seen from the side, bright along its edges
        alpha = clamp(0.17 + 0.50 * fres + 0.62 * edge + 0.16 * frame + 0.5 * max(sheen.r, max(sheen.g, sheen.b)), 0.0, 0.94) * SHOW;
        col = col * 1.15 + sky * 0.25;
    }
    float deep = max(-v_wp.y, 0.0);
    float fog = 1.0 - exp(-(dist * dist * 0.00085 + dist * 0.016) * (1.0 - 0.80 * CLEAR));
    col = mix(col, vec3(0.030, 0.045, 0.110) + glow * 0.3, 1.0 - exp(-deep * 0.16));
    col = mix(col, air(-V), fog);
    if (v_cube.y > 0.5) alpha *= 1.0 - 0.75 * fog;
    gl_FragColor = vec4(finish(col * lit(length(v_wp.xz) - 1.5)), alpha);
}
"""

# a sheet of fog at some depth; several of them, one above the other
SHEET_V = """
attribute vec2 a_xy;
uniform mat4 VP;
uniform float LEVEL;
varying vec3 v_wp;
void main() { v_wp = vec3(a_xy.x * 46.0, LEVEL, a_xy.y * 46.0); gl_Position = VP * vec4(v_wp, 1.0); }
"""
SHEET_F = _LIT + """
uniform float LEVEL;
varying vec3 v_wp;
void main() {
    vec3 view = EYE - v_wp;
    float dist = length(view), r = length(v_wp.xz), a = TAU * P, deep = -LEVEL;
    vec3 V = view / dist;
    // it turns round the middle, and is wound up there
    float turn = a * (mod(floor(deep * 1.3), 2.0) < 0.5 ? 1.0 : -1.0) + 2.6 * exp(-r * 0.26) + deep * 0.7, c = cos(turn), s = sin(turn);
    vec2 q = vec2(c * v_wp.x - s * v_wp.z, s * v_wp.x + c * v_wp.z);
    float n = clouds(q * (0.26 + 0.012 * deep) + deep * 2.3 + vec2(cos(a), sin(a)) * 0.9);
    n = 0.68 * n + 0.32 * clouds(q * 0.78 - deep + vec2(sin(a), cos(a)) * 0.7);
    float cover = smoothstep(0.30, 0.74, n + 0.06 * exp(-r * r * 0.05)) * (0.30 + 0.06 * deep);
    vec3 light = vec3(0.0);
    for (int i = 0; i < 7; i++) {
        vec3 L = ORB[i] - v_wp;
        float d2 = dot(L, L);
        light += ORBC[i] / (1.0 + 0.34 * d2 + 0.010 * d2 * d2);
    }
    float w = waves(r);
    vec3 col = mix(vec3(0.085, 0.122, 0.285), vec3(0.014, 0.022, 0.066), clamp(deep / 8.5, 0.0, 1.0)) * (0.25 + 1.35 * n) * (1.25 + 0.95 * exp(-r * r * 0.07));
    col += light * 0.42 * exp(-deep * 0.12) + w * vec3(0.022, 0.038, 0.095) * exp(-deep * 0.2);
    float fog = 1.0 - exp(-(dist * dist * 0.00085 + dist * 0.022) * (1.0 - 0.80 * CLEAR));
    col = mix(col, air(-V), fog);
    cover *= smoothstep(0.4, 4.0, dist) * (1.0 - smoothstep(24.0, 44.0, r)) * (0.35 + 0.65 * smoothstep(0.02, 0.22, abs(V.y)));
    gl_FragColor = vec4(finish(col * lit(r)), clamp(cover, 0.0, 0.9));
}
"""
DEPTHS = (10.5, 8.2, 6.3, 4.7, 3.3, 2.1, 1.1)  # how deep the sheets are, the lowest first

# thin rings of light that hang round the middle, each at a height of its own
RING_V = """
attribute vec4 a_ring;     // which one, its angle, which side, how far out
uniform mat4 VP;
varying vec4 v_ring;
varying vec3 v_wp;
void main() {
    float n = a_ring.x, r = a_ring.w + a_ring.z * 0.045 * (1.0 + 0.04 * a_ring.w);
    vec3 c = vec3(cos(a_ring.y) * r, 0.15 - 0.55 * n + 0.30 * sin(TAU * ((2.0 + mod(n, 2.0)) * P + n * 0.3)), sin(a_ring.y) * r);
    v_ring = a_ring; v_wp = c;
    gl_Position = VP * vec4(c, 1.0);
}
"""
RING_F = """
varying vec4 v_ring;
varying vec3 v_wp;
void main() {
    float n = v_ring.x, k = 1.0 - abs(v_ring.z), a = TAU * P;
    float m = 1.0 + n, way = mod(n, 2.0) < 0.5 ? 1.0 : -1.0;
    float run = pow(0.5 + 0.5 * cos(m * v_ring.y - way * a * (5.0 - n)), 26.0), other = pow(0.5 + 0.5 * cos(m * v_ring.y + way * a * (3.0 + n)), 26.0);
    vec3 col = vec3(0.050, 0.085, 0.220) + vec3(1.2, 0.55, 0.20) * run + vec3(0.30, 0.55, 1.4) * other;
    float dist = length(EYE - v_wp), fog = exp(-(dist * dist * 0.00085 + dist * 0.022) * (1.0 - 0.80 * CLEAR));
    gl_FragColor = vec4(col * k * k * fog * smoothstep(0.3, 2.0, dist) * lit(length(v_wp.xz)) * 0.9, 1.0);
}
"""

# fog that hangs in the air: soft, uneven, slowly turning
FOG_V = """
attribute vec2 a_xy;
attribute vec4 a_fog;      // which one, its distance from the middle, its height, its size
uniform mat4 VP;
uniform vec3 RIGHT, UP;
uniform float SHOW;
varying vec2 v_xy, v_seed;
varying vec4 v_c;
void main() {
    float n = a_fog.x, h = fract(n * 0.6180), g = fract(n * 0.4142 + 0.3);
    float a = TAU * (h + (mod(n, 2.0) < 0.5 ? 1.0 : -1.0) * P);
    float r = a_fog.y + 0.6 * sin(TAU * (2.0 * P + g));
    vec3 c = vec3(cos(a) * r, a_fog.z + 0.25 * sin(TAU * (3.0 * P + h)), sin(a) * r);
    float size = a_fog.w * (1.0 + 0.16 * BASS);
    // flat and wide down there, round from above
    vec3 up = mix(UP * 0.42, UP, CLEAR);
    float close = length(EYE - c);
    vec3 tone = mix(vec3(0.075, 0.105, 0.235), mix(vec3(0.095, 0.075, 0.215), vec3(0.060, 0.120, 0.215), step(0.5, g)), step(0.45, h));
    v_c = vec4(tone, 0.42 * (0.75 + 0.25 * sin(TAU * (2.0 * P + g * 3.0))) * smoothstep(size * 0.45, size * 1.6 + 1.0, close) * SHOW * (1.0 + 0.8 * BASS)
               * (1.0 - smoothstep(LIT - 2.0, LIT + 0.5, r)) * (1.0 - smoothstep(1.2, 2.1, WAKING)));
    v_xy = a_xy; v_seed = vec2(n * 3.7, n * 1.9);
    gl_Position = VP * vec4(c + (RIGHT * a_xy.x + up * a_xy.y) * size, 1.0);
}
"""
FOG_F = """
varying vec2 v_xy, v_seed;
varying vec4 v_c;
void main() {
    float d = dot(v_xy, v_xy);
    if (d > 1.0) discard;
    float a = TAU * P, k = (1.0 - d) * (1.0 - d);
    float n = clouds(v_xy * 1.5 + v_seed + vec2(cos(a), sin(a)) * 0.8);
    gl_FragColor = vec4(finish(v_c.rgb), v_c.a * k * smoothstep(0.22, 0.78, n));
}
"""

# the lights, their halos, their trails and the dust: small round sprites, all added up
DOT_V = """
attribute vec2 a_xy;
attribute vec4 a_dot;      // what it is (0 light, 1 halo, 2 dust, 3 mist, 4 small light, 5 its halo), which one, how far back on the trail, a seed
uniform mat4 VP;
uniform vec3 RIGHT, UP;
uniform float SHOW;
varying vec2 v_xy;
varying vec3 v_c;
vec3 path(float n, float p) {
    float turns = 2.0 + mod(n, 3.0);
    float dir = mod(n, 2.0) < 0.5 ? 1.0 : -1.0;
    float a = TAU * (dir * turns * p + n / 7.0);
    float r = 3.9 + 1.9 * sin(TAU * (3.0 * p + n * 0.31)) + 0.7 * sin(TAU * (7.0 * p + n * 0.17));
    float y = 2.1 + 1.25 * sin(TAU * (4.0 * p + n * 0.23)) + 0.35 * sin(TAU * (9.0 * p + n * 0.4));
    return vec3(cos(a) * r, y, sin(a) * r);
}
vec3 lead(float n, float w) {          // woken: they gather in a ring and wind down into the middle, ahead of the camera
    float u = clamp((w - 0.55) / 1.75, 0.0, 1.0);
    float e = u * u * (3.0 - 2.0 * u);
    float a = TAU * n / 7.0 + 1.5 * w + 7.5 * u * u;
    float r = mix(6.2, 0.10, e);
    return vec3(cos(a) * r, mix(3.6, -5.5, e * e), sin(a) * r);
}
vec3 where(float n, float p, float w) {
    vec3 c = path(n, p);
    if (w <= 0.0) return c;
    float k = clamp(w / 0.95, 0.0, 1.0);
    return mix(c, lead(n, w), k * k * (3.0 - 2.0 * k));
}
vec3 small(float n, float p, float w) {  // many more, further out; woken, they're drawn into the middle as well
    float h1 = fract(n * 0.6180), h2 = fract(n * 0.3771 + 0.2), h3 = fract(n * 0.7370 + 0.5);
    float dir = mod(n, 2.0) < 0.5 ? 1.0 : -1.0, k = smoothstep(0.65, 2.15, w);
    float a = TAU * (dir * (1.0 + mod(n, 3.0)) * p + h1) + 3.2 * k * k;
    float r = 5.2 + 10.5 * h2 + 1.4 * sin(TAU * (3.0 * p + h1));
    float y = 0.95 + 2.3 * h3 + 0.5 * sin(TAU * (5.0 * p + h2));
    return vec3(cos(a) * r * (1.0 - k), mix(y, -4.5, k * k), sin(a) * r * (1.0 - k));
}
vec3 tint(float n) {
    if (n < 0.5) return vec3(1.00, 0.40, 0.14);
    if (n < 1.5) return vec3(0.30, 0.52, 1.00);
    if (n < 2.5) return vec3(1.00, 0.62, 0.24);
    if (n < 3.5) return vec3(0.56, 0.36, 1.00);
    if (n < 4.5) return vec3(1.00, 0.86, 0.66);
    if (n < 5.5) return vec3(0.22, 0.78, 0.96);
    return vec3(1.00, 0.34, 0.30);
}
void main() {
    vec3 c; float size, bright;
    if (a_dot.x < 1.5) {
        float back = a_dot.z;
        c = where(a_dot.y, P - back * 0.00062, WAKING - back * 0.0075);
        float k = 1.0 - back / 96.0;
        if (a_dot.x < 0.5) { size = 0.17 * (0.25 + 0.75 * k) * (back < 0.5 ? 1.35 : 1.0); bright = (back < 0.5 ? 1.0 : 0.16 * k * k); }
        else { size = 2.5; bright = 0.15; }
        v_c = tint(a_dot.y) * bright;
        if (a_dot.x < 0.5 && back < 0.5) v_c = mix(v_c, vec3(1.0), 0.55);
    } else if (a_dot.x < 2.5) {
        float s = a_dot.w;
        float a = TAU * (s * 17.0 + (s < 0.5 ? 1.0 : -1.0) * P);
        float r = 1.5 + 17.0 * fract(s * 71.3);
        c = vec3(cos(a) * r, 0.15 + 8.5 * fract(s * 37.7) + 0.5 * sin(TAU * (2.0 * P + s * 9.0)), sin(a) * r);
        size = 0.014 + 0.024 * fract(s * 91.7);
        v_c = vec3(0.35, 0.48, 0.85) * (0.10 + 0.16 * (0.5 + 0.5 * sin(TAU * (floor(s * 5.0 + 4.0) * P + s * 31.0)))) * (1.0 + 0.8 * CLEAR);
    } else if (a_dot.x < 3.5) {
        float n = a_dot.y, h1 = fract(n * 0.6180), h2 = fract(n * 0.4142 + 0.3), h3 = fract(n * 0.7321);
        float a = TAU * (h1 + (mod(n, 2.0) < 0.5 ? 1.0 : -1.0) * P);
        float r = 3.0 + 13.0 * h2;
        c = vec3(cos(a) * r, 0.5 + 1.1 * h3, sin(a) * r);
        size = 3.0 + 3.2 * h3;
        v_c = mix(mix(vec3(0.16, 0.26, 0.85), vec3(0.42, 0.18, 0.85), step(0.35, h1)), mix(vec3(0.10, 0.50, 0.75), vec3(0.85, 0.32, 0.14), step(0.82, h1)), step(0.62, h1));
        v_c *= 0.052 * (0.7 + 0.3 * sin(TAU * (3.0 * P + h2))) * (0.45 + 0.75 * CLEAR);
    } else {
        float back = a_dot.z;
        c = small(a_dot.y, P - back * 0.00030, WAKING - back * 0.006);
        float k = 1.0 - back / 30.0;
        if (a_dot.x < 4.5) { size = 0.075 * (0.3 + 0.7 * k) * (back < 0.5 ? 1.4 : 1.0); bright = back < 0.5 ? 0.95 : 0.17 * k * k; }
        else { size = 1.15; bright = 0.10; }
        v_c = tint(mod(a_dot.y * 3.0, 7.0)) * bright;
        if (a_dot.x < 4.5 && back < 0.5) v_c = mix(v_c, vec3(0.9), 0.4);
        if (WAKING > 0.0) v_c *= 1.0 - smoothstep(1.75, 2.25, WAKING);
    }
    v_c *= SHOW * (1.0 - smoothstep(LIT - 2.0, LIT + 0.5, length(c.xz)));
    if (a_dot.x < 1.5 && WAKING > 0.0) {   // close together they'd be one white blot: smaller and softer there
        float u = smoothstep(1.70, 2.20, WAKING);
        v_c *= (1.0 - 0.48 * u) * (1.0 - smoothstep(2.15, 2.55, WAKING));
        size *= 1.0 - 0.36 * u;
    }
    // what comes close to the camera fades, so nothing pops in or out as it passes
    float close = length(EYE - c);
    v_c *= smoothstep(size * 0.5 + 0.1, size * 1.7 + 0.6, close);
    v_xy = a_xy;
    gl_Position = VP * vec4(c + (RIGHT * a_xy.x + UP * a_xy.y) * size, 1.0);
}
"""
DOT_F = """
varying vec2 v_xy;
varying vec3 v_c;
void main() {
    float d = dot(v_xy, v_xy);
    if (d > 1.0) discard;
    float k = 1.0 - d;
    gl_FragColor = vec4(v_c * k * k * k, 1.0);
}
"""

# the seven strings: each trembles while a light passes it
STRING_V = """
attribute vec3 a_s;        // which string, how far up (0..1), which side
uniform mat4 VP;
uniform vec3 RIGHT, ORB[7], ORBC[7];
uniform float SHOW;
varying float v_side, v_up;
varying vec3 v_c;
void main() {
    float n = a_s.x, up = a_s.y;
    float a = TAU * n / 7.0 + 0.3;
    vec3 foot = vec3(cos(a) * 1.25, 0.0, sin(a) * 1.25);
    vec3 col = vec3(0.15, 0.22, 0.44);
    float stir = 0.0;
    for (int i = 0; i < 7; i++) {
        vec2 d = ORB[i].xz - foot.xz;
        float k = exp(-dot(d, d) * 0.30);
        stir += k;
        col += ORBC[i] * k * 1.1;
    }
    float wave = sin(3.14159 * up) * sin(TAU * (216.0 + 18.0 * n) * P) + 0.5 * sin(TAU * up) * sin(TAU * (306.0 + 18.0 * n) * P);
    vec3 side = vec3(-sin(a), 0.0, cos(a));
    float over = max(0.0, up - 0.55) / 0.45;
    float tone = BANDS[int(n) * 2 + 1];
    col += (ORBC[int(n)] * 0.8 + vec3(0.25, 0.30, 0.45)) * tone * 1.3;
    vec3 c = foot * (1.0 + 0.55 * over * over) + vec3(0.0, up * 19.0 - 10.5, 0.0) + side * wave * (min(stir, 1.0) * 0.10 + tone * 0.34);
    v_side = a_s.z; v_up = up;
    v_c = col * SHOW * smoothstep(0.12, 0.85, length(EYE - c));
    gl_Position = VP * vec4(c + RIGHT * a_s.z * 0.050, 1.0);
}
"""
STRING_F = """
varying float v_side, v_up;
varying vec3 v_c;
void main() {
    float k = 1.0 - abs(v_side);
    float ends = smoothstep(0.06, 0.52, v_up) * (1.0 - smoothstep(0.75, 1.0, v_up));
    gl_FragColor = vec4(v_c * (k * k * 0.55 + smoothstep(0.72, 1.0, k) * 0.9) * ends, 1.0);
}
"""

# the title: the icon's parts, the letters, and light; all with their colours already multiplied by how much they cover
PART_V = """
attribute vec2 a_xy;
uniform vec4 BOX;          // middle and half size, -1..1
varying vec2 v_uv, v_xy, v_p;
void main() {
    v_xy = a_xy; v_uv = a_xy * 0.5 + 0.5;
    v_p = BOX.xy + a_xy * BOX.zw;
    gl_Position = vec4(v_p, 0.0, 1.0);
}
"""
PART_F = """
uniform sampler2D TEX;
uniform vec4 TINT;
uniform float KIND, BLUR, SWEEP;
varying vec2 v_uv, v_xy, v_p;
void main() {
    if (KIND < 0.5) {              // a picture, perhaps out of focus, perhaps with a gleam going over it
        vec4 c = texture2D(TEX, v_uv, BLUR) * TINT.a;
        float gleam = exp(-pow((v_p.x + v_p.y * 0.30 - SWEEP) / 0.075, 2.0));
        gl_FragColor = vec4(c.rgb * TINT.rgb + c.a * gleam * vec3(1.0, 0.86, 0.66) * 0.75, c.a);
    } else if (KIND < 1.5) {       // a round glow
        float k = max(1.0 - length(v_xy), 0.0);
        gl_FragColor = vec4(TINT.rgb * TINT.a * k * k * k, 0.0);
    } else if (KIND < 2.5) {       // a streak, as bright light makes in a wide lens
        float y = v_xy.y * 9.0, k = exp(-y * y) * exp(-abs(v_xy.x) * 3.0) * (1.0 - v_xy.x * v_xy.x);
        float core = exp(-y * y * 14.0) * exp(-abs(v_xy.x) * 1.6) * (1.0 - v_xy.x * v_xy.x);
        gl_FragColor = vec4((TINT.rgb * k * 0.55 + (TINT.rgb * 0.5 + 0.5) * core * 0.8) * TINT.a, 0.0);
    } else if (KIND < 3.5) {       // an upright beam
        float x = v_xy.x * 3.0, ends = 1.0 - smoothstep(0.72, 1.0, abs(v_xy.y));
        gl_FragColor = vec4(TINT.rgb * TINT.a * ends * (exp(-x * x * 10.0) + 0.30 * exp(-x * x)), 0.0);
    } else {                       // one colour
        gl_FragColor = vec4(TINT.rgb * TINT.a, TINT.a);
    }
}
"""
FLAT_V = """
attribute vec2 a_xy;
varying vec2 v_uv;
void main() { v_uv = a_xy * 0.5 + 0.5; gl_Position = vec4(a_xy, 0.0, 1.0); }
"""
FLAT_F = """
uniform sampler2D TEX;
uniform float ALPHA;
varying vec2 v_uv;
void main() { gl_FragColor = vec4(texture2D(TEX, v_uv).rgb, ALPHA); }
"""

COLOURS = ((1.00, .40, .14), (.30, .52, 1.00), (1.00, .62, .24), (.56, .36, 1.00), (1.00, .86, .66), (.22, .78, .96), (1.00, .34, .30))


def orb(n: int, p: float, waking: float = -1.0) -> tuple[float, float, float]:
    """Where light n is; the same as where() in the shader."""
    d = 1 if n % 2 == 0 else -1
    a = TAU * (d * (2 + n % 3) * p + n / 7)
    r = 3.9 + 1.9 * math.sin(TAU * (3 * p + n * .31)) + .7 * math.sin(TAU * (7 * p + n * .17))
    y = 2.1 + 1.25 * math.sin(TAU * (4 * p + n * .23)) + .35 * math.sin(TAU * (9 * p + n * .4))
    x, z = math.cos(a) * r, math.sin(a) * r
    if waking > 0:
        u = max(0.0, min(1.0, (waking - .55) / 1.75))
        e = u * u * (3 - 2 * u)
        a = TAU * n / 7 + 1.5 * waking + 7.5 * u * u
        r = 6.2 + (.10 - 6.2) * e
        k = min(1.0, waking / .95)
        k = k * k * (3 - 2 * k)
        x, y, z = x + (math.cos(a) * r - x) * k, y + (3.6 + (-5.5 - 3.6) * e * e - y) * k, z + (math.sin(a) * r - z) * k
    return x, y, z


def smooth(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * x * (x * (6 * x - 15) + 10)


def out_expo(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1.0 if x >= 1 else 1 - 2 ** (-9 * x)


def out_back(x: float) -> float:
    x = max(0.0, min(1.0, x)) - 1
    return 1 + 2.2 * x * x * x + 1.2 * x * x


def ramp(t: float, a: float, b: float) -> float:
    return max(0.0, min(1.0, (t - a) / (b - a)))


def towers(watched: list[float], seed: int = 7) -> array:
    """The field: a low inner ring (its towers grow with what was watched), room for the camera, tall ones around."""
    rnd = random.Random(seed)
    out = array("f")

    def box(x, z, half, y0, y1, ident, weight):
        for nx, ny, nz in ((1, 0, 0), (-1, 0, 0), (0, 0, 1), (0, 0, -1), (0, 1, 0)):
            if ny:
                pts = [(-half, y1, -half, 0, 0), (half, y1, -half, 2 * half, 0), (half, y1, half, 2 * half, 2 * half), (-half, y1, half, 0, 2 * half)]
                w, h = 2 * half, 2 * half
            else:
                w, h = 2 * half, y1 - y0
                pts = []
                for s, y, v in ((-1, y0, 0), (1, y0, 0), (1, y1, h), (-1, y1, h)):
                    pts.append((nx * half if nx else s * half, y, nz * half if nz else s * half, (s + 1) * half, v))
            for i in (0, 1, 2, 0, 2, 3):
                px, py, pz, u, v = pts[i]
                out.extend((x + px, py, z + pz, nx, ny, nz, u, v, w, h, ident, weight))

    def tower(x, z, half, top, weight):
        """A pillar up to this height; below it goes on out of sight."""
        ident, y = rnd.random(), 0.0
        if top <= .05:
            part = rnd.uniform(.5, 1.3)
            box(x, z, half * rnd.uniform(.94, 1.0), top - part, top, ident, weight)
            y = top - part - .05
        else:
            while y < top - .05:
                part = min(top - y, rnd.uniform(.55, 1.5))
                if top - y - part < .35:
                    part = top - y
                box(x, z, half * rnd.uniform(.94, 1.0), y, y + part - .045, ident, weight)
                y += part
            y = -.05
        box(x, z, half * .97, -17.0, y, ident, weight * .4)

    def depth():
        """How far up one comes: to the level of the others, below it, or far below."""
        k = rnd.random()
        return rnd.uniform(-.15, .60) if k < .46 else rnd.uniform(-1.7, -.2) if k < .74 else rnd.uniform(-4.6, -1.7)

    ring, between = [], []
    step = 1.16
    for i in range(-8, 9):
        for k in range(-8, 9):
            x, z = (i + (k % 2) * .5) * step, k * step * .9
            if 2.9 < math.hypot(x, z) < 8.4:
                ring.append((x + rnd.uniform(-.10, .10), z + rnd.uniform(-.10, .10)))
            x, z = x + step * .5, z + step * .45
            if 2.6 < math.hypot(x, z) < 12.8:
                between.append((x, z))
    ring.sort(key=lambda q: math.atan2(q[1], q[0]) * 7.3 % 1)  # scattered around
    for n, (x, z) in enumerate(ring):
        w = watched[n] if n < len(watched) else 0.0
        tower(x, z, rnd.uniform(.28, .43), rnd.uniform(.1, .5) + .5 + 2.0 * w if w else depth(), w)
    for x, z in between:  # thin ones in the gaps, further down
        if rnd.random() < .62:
            tower(x, z, rnd.uniform(.08, .13), rnd.uniform(-5.5, -.6), 0.0)
    for n in range(22):  # and some deep in the middle
        a, r = rnd.uniform(0, TAU), rnd.uniform(1.75, 2.75)
        tower(math.cos(a) * r, math.sin(a) * r, rnd.uniform(.12, .24), rnd.uniform(-9.0, -3.2), 0.0)
    for i in range(-12, 13):  # the ring the camera goes round in: low ones
        for k in range(-13, 14):
            x, z = (i + (k % 2) * .5) * 1.24 + rnd.uniform(-.12, .12), k * 1.10 + rnd.uniform(-.12, .12)
            if 8.95 < math.hypot(x, z) < 12.85 and rnd.random() < .94:
                tower(x, z, rnd.uniform(.30, .46), depth(), 0.0)
    for i in range(-13, 14):
        for k in range(-13, 14):
            x, z = (i + (k % 2) * .5) * 2.4 + rnd.uniform(-.4, .4), k * 2.2 + rnd.uniform(-.4, .4)
            r = math.hypot(x, z)
            if 13.2 < r < 30 and rnd.random() < .93:
                tall = 1.6 + (r - 13) * .17
                top = rnd.uniform(.5, 1.0) * tall * (2.1 if rnd.random() < .16 else 1.0) + .6 if rnd.random() < .70 else rnd.uniform(-4.0, .3)
                tower(x, z, rnd.uniform(.5, .95), top, 0.0)
    return out


class Scene:
    """The drawing. Needs a current OpenGL context for everything."""

    def __init__(self, gl, watched: list[float]):
        self.gl = gl
        self.keep: list = []
        self.places: dict[tuple[int, str], int] = {}
        self.sky = self._program(SKY_V, SKY_F, "a_xy")
        self.box = self._program(BOX_V, BOX_F, "a_pos", "a_nrm", "a_face", "a_id")
        self.sheet = self._program(SHEET_V, SHEET_F, "a_xy")
        self.cube = self._program(CUBE_V, CUBE_F, "a_at", "a_nrm", "a_cube")
        self.ring = self._program(RING_V, RING_F, "a_ring")
        self.dot = self._program(DOT_V, DOT_F, "a_xy", "a_dot")
        self.string = self._program(STRING_V, STRING_F, "a_s")
        self.fog = self._program(FOG_V, FOG_F, "a_xy", "a_fog")
        self.part = self._program(PART_V, PART_F, "a_xy")
        self.flat = self._program(FLAT_V, FLAT_F, "a_xy")
        quad = [(-1, -1), (1, -1), (1, 1), (-1, -1), (1, 1), (-1, 1)]
        self.m_quad = self._mesh(array("f", [v for q in quad for v in q]), 2)
        self.m_box = self._mesh(towers(watched), 3, 3, 4, 2)
        def sprites(which):
            return self._mesh(array("f", [v for s in which for q in quad for v in (*q, *s)]), 2, 4)
        self.m_dots = sprites([(0, n, b, 0) for n in range(7) for b in range(96)] + [(2, 0, 0, random.Random(i).random()) for i in range(900)]
                              + [(4, n, b, 0) for n in range(30) for b in range(30)])
        rnd, hang = random.Random(11), []
        for n, (near, far, low, high, size) in enumerate([(1.2, 4.2, -2.6, -.3, 2.2)] * 12 + [(5.0, 9.4, -2.2, .4, 2.8)] * 14 + [(11.5, 14.6, -1.6, 1.0, 3.6)] * 14
                                                         + [(16.0, 20.0, .8, 3.2, 5.0)] * 12 + [(21.0, 27.0, 1.0, 5.0, 7.0)] * 14):
            hang.append((n, rnd.uniform(near, far), rnd.uniform(low, high), size * rnd.uniform(.8, 1.25)))
        self.m_fog = sprites(hang)
        self.m_halos = sprites([(3, n, 0, 0) for n in range(20)] + [(5, n, 0, 0) for n in range(30)] + [(1, n, 0, 0) for n in range(7)])
        def cubes(which):
            data = array("f")
            for n, glass, size in which:
                for axis in range(3):
                    for side in (-1, 1):
                        nrm, u, v = [0.0] * 3, [0.0] * 3, [0.0] * 3
                        nrm[axis], u[(axis + 1) % 3], v[(axis + 2) % 3] = side, 1.0, side  # u x v is the way out
                        for a, b in quad:
                            data.extend((*(nrm[i] + a * u[i] + b * v[i] for i in range(3)), *nrm, n, glass, size))
            return self._mesh(data, 3, 3, 3)
        rnd, solid, glass = random.Random(5), [], []
        for n in range(88):
            size = rnd.uniform(.13, .34) if n % 4 < 2 else rnd.uniform(.22, .62)
            (solid if rnd.random() < .42 else glass).append((n, size))
        self.m_solid = cubes([(n, 0, z) for n, z in solid])
        self.m_glass = cubes([(n, 1, z) for n, z in glass])
        rings = array("f")
        for n, r in enumerate((2.72, 8.62, 13.0, 17.6)):
            for i in range(160):
                a, b = i / 160 * TAU, (i + 1) / 160 * TAU
                for ang, side in ((a, -1), (a, 1), (b, 1), (a, -1), (b, 1), (b, -1)):
                    rings.extend((n, ang, side, r))
        self.m_rings = self._mesh(rings, 4)
        strings = array("f")
        for n in range(7):
            for i in range(48):
                a, b = i / 48, (i + 1) / 48
                for up, side in ((a, -1), (a, 1), (b, 1), (a, -1), (b, 1), (b, -1)):
                    strings.extend((n, up, side))
        self.m_strings = self._mesh(strings, 3)

    def _program(self, vert: str, frag: str, *attributes: str) -> QOpenGLShaderProgram:
        p = QOpenGLShaderProgram()
        for kind, src in ((QOpenGLShader.Vertex, _BOTH + vert), (QOpenGLShader.Fragment, _BOTH + _FRAG + frag)):
            if not p.addShaderFromSourceCode(kind, src.lstrip()):
                raise RuntimeError(p.log())
        for i, a in enumerate(attributes):
            p.bindAttributeLocation(a, i)
        if not p.link():
            raise RuntimeError(p.log())
        return p

    def _set(self, p: QOpenGLShaderProgram, name: str, value):
        at = self.places.get((id(p), name))
        if at is None:
            at = self.places[id(p), name] = p.uniformLocation(name)
        if at < 0:
            return
        if isinstance(value, float):
            p.setUniformValue1f(at, value)
        elif isinstance(value, int):
            p.setUniformValue1i(at, value)
        else:
            p.setUniformValue(at, value)

    def _mesh(self, data: array, *sizes: int):
        vao = QOpenGLVertexArrayObject()
        vao.create()
        vao.bind()
        vbo = QOpenGLBuffer(QOpenGLBuffer.VertexBuffer)
        vbo.create()
        vbo.bind()
        raw = data.tobytes()
        vbo.allocate(raw, len(raw))
        stride, offset = sum(sizes) * 4, 0
        for i, n in enumerate(sizes):
            self.gl.glEnableVertexAttribArray(i)
            self.sky.setAttributeBuffer(i, GL_FLOAT, offset, n, stride)
            offset += n * 4
        vbo.release()
        vao.release()
        self.keep.append(vbo)
        return vao, len(data) // sum(sizes)

    def _draw(self, mesh):
        vao, n = mesh
        vao.bind()
        self.gl.glDrawArrays(GL_TRIANGLES, 0, n)
        vao.release()

    @staticmethod
    def camera(p: float, arrive: float, calm: bool, waking: float = -1.0) -> tuple[QVector3D, QVector3D, float]:
        """Where it is, what it looks at, and how much further it sees than usual (degrees)."""
        a = TAU * (0.35 if calm else p)
        r = 11.1 + .55 * math.sin(TAU * 2 * p) * (not calm)
        y = 3.7 + .9 * math.sin(TAU * (p + .2)) * (not calm)
        still, wide = 0.0 if calm else 1.0, 0.0  # what it looks at wanders a little: nothing stays in one place
        at = QVector3D(.75 * math.sin(TAU * 3 * p) * still, 2.35 + .65 * math.sin(TAU * 2 * p + 1) * still,
                       .75 * math.cos(TAU * 4 * p + .6) * still)
        if arrive < 1:  # from high above the middle, winding down into the loop
            k = 1 - smooth((arrive - .10) / .90)
            a -= 1.9 * k + .10 * (1 - min(1.0, arrive / .10)) * k
            up = k ** .8
            r, y = r + (.75 - r) * k, y + (HIGH - y) * up + 1.2 * (1 - smooth(arrive / .35)) * k
            at = at * (1 - k)
        if waking > 0 and not calm:
            e = smooth(waking / RISEN)
            a += .9 * e + .55 * waking * e
            r, y = r + (.75 - r) * e, y + (HIGH - 2.5 - y) * e ** .85
            at = at * (1 - e)
            d = max(0.0, min(1.0, (waking - RISEN * .86) / DIVE))
            d = .25 * d * d + .75 * d * d * d
            r, y, wide = r + (.10 - r) * d, y + (-3.4 - y) * d, 30 * d * d
            at = at * (1 - d) + QVector3D(0, -12.0, 0) * d
        return QVector3D(math.cos(a) * r, y, math.sin(a) * r), at, wide

    def paint(self, w: int, h: int, p: float, arrive: float, rise: float, show: float, calm: bool, waking: float = -1.0,
              since: float = 99.0, music: tuple | None = None, pose: tuple | None = None, tint: tuple | None = None,
              lens: tuple | None = None):
        """music: (16 levels 0..1, the bass, how far out a beat's wave is, how strong). pose: where the camera is instead, how it's
        turned (a quaternion) and how much wider it sees. tint: (a colour, how much of the lights has it). lens: how much larger it's seen, and how far beside the middle"""
        gl, aspect = self.gl, w / max(1, h)
        eye, at, wide = self.camera(p, arrive, calm, waking) if pose is None else pose
        clear = max(0.0, min(1.0, (eye.y() - 5.0) / 9.0))
        reach = 1e4 if calm else .6 + since * 4.4 + 9 * max(0.0, since - 2.8) ** 2  # at first only the middle is lit
        swell = QVector2D(0, 0)
        if waking > 0 and not calm:  # a wave comes in with the lights
            swell = QVector2D(17 * (1 - smooth((waking - .80) / 1.35)), 1.5 * ramp(waking, .75, 1.0) * (1 - ramp(waking, 2.0, 2.2)))
        elif since < 6 and not calm:  # a wave goes out and lights the field
            swell = QVector2D(max(0.0, reach - 1.7) if since < 3.2 else 12.4 + (since - 3.2) * 4.4, 1.7 * ramp(since, .1, .5) * (1 - ramp(since, 2.6, 4.6)))
        if music is not None and music[3] > 0:
            swell = QVector2D(music[2], music[3])
        view, proj = QMatrix4x4(), QMatrix4x4()
        if pose is None:
            view.lookAt(eye, at, QVector3D(0, 1, 0))
        else:
            view.rotate(at.conjugated())
            view.translate(eye * -1)
        fov = (46.0 if aspect >= 1 else 62.0) + wide
        proj.perspective(fov, aspect, .1, 120)
        near, sx, sy = lens or (1.0, 0.0, 0.0)
        if lens is not None:
            m = QMatrix4x4()
            m.translate(sx, sy, 0)
            m.scale(near, near, 1)
            proj = m * proj
        vp = proj * view
        right = QVector3D(view.row(0).toVector3D())
        up = QVector3D(view.row(1).toVector3D())
        fwd = QVector3D(view.row(2).toVector3D()) * -1
        t = math.tan(math.radians(fov / 2))
        orbs = [QVector3D(*orb(n, p, waking)) for n in range(7)]
        gathered = 1 - .45 * ramp(waking, 1.5, 2.2)
        cols = [QVector3D(*c) * (show * gathered) for c in COLOURS]
        if tint is not None and tint[1] > 0:
            cols = [c * (1 - tint[1] * (.55 + .06 * n)) + QVector3D(*tint[0]) * (tint[1] * (.55 + .06 * n) * max(.4, c.length())) for n, c in enumerate(cols)]

        def use(prog, lit=False):
            prog.bind()
            self._set(prog, "P", p)
            self._set(prog, "EYE", eye)
            self._set(prog, "CLEAR", clear)
            self._set(prog, "WAKING", waking)
            self._set(prog, "LIT", float(reach))
            self._set(prog, "SWELL", swell)
            self._set(prog, "VP", vp)
            self._set(prog, "RIGHT", right)
            self._set(prog, "UP", up)
            self._set(prog, "SHOW", show)
            if music is not None:
                for i, x in enumerate(music[0]):
                    self._set(prog, f"BANDS[{i}]", float(x))
                self._set(prog, "BASS", float(music[1]))
            if lit:
                for i in range(7):
                    self._set(prog, f"ORB[{i}]", orbs[i])
                    self._set(prog, f"ORBC[{i}]", cols[i])

        gl.glViewport(0, 0, w, h)
        gl.glDisable(GL_BLEND)
        gl.glDisable(GL_DEPTH_TEST)
        gl.glClearColor(0, 0, 0, 1)
        gl.glDepthMask(True)
        gl.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        gl.glDepthMask(False)
        use(self.sky)
        self._set(self.sky, "RIGHT", right * (t * aspect / near))
        self._set(self.sky, "UP", up * (t / near))
        self._set(self.sky, "FWD", fwd - right * (t * aspect * sx / near) - up * (t * sy / near))
        self._draw(self.m_quad)
        gl.glEnable(GL_DEPTH_TEST)
        gl.glDepthMask(True)
        use(self.box, True)
        self._set(self.box, "RISE", rise)
        self._draw(self.m_box)
        use(self.cube, True)
        self._draw(self.m_solid)
        gl.glDepthMask(False)
        gl.glEnable(GL_BLEND)
        gl.glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
        use(self.sheet, True)
        for deep in DEPTHS if eye.y() > -DEPTHS[-1] else [d for d in DEPTHS if -d < eye.y()]:
            self._set(self.sheet, "LEVEL", -deep)
            self._draw(self.m_quad)
        use(self.fog)
        self._draw(self.m_fog)
        use(self.cube, True)
        gl.glEnable(GL_CULL_FACE)
        for side in (GL_FRONT, GL_BACK):  # first their far sides, then the near ones
            gl.glCullFace(side)
            self._draw(self.m_glass)
        gl.glDisable(GL_CULL_FACE)
        gl.glBlendFunc(GL_ONE, GL_ONE)
        use(self.ring)
        self._draw(self.m_rings)
        use(self.string, True)
        self._draw(self.m_strings)
        use(self.dot)
        self._draw(self.m_dots)
        gl.glDisable(GL_DEPTH_TEST)
        self._draw(self.m_halos)
        gl.glDisable(GL_BLEND)
        gl.glDepthMask(True)
        self.solid()

    def solid(self):
        """Blending leaves transparency behind, through which the window would show."""
        gl = self.gl
        gl.glColorMask(False, False, False, True)
        gl.glClearColor(0, 0, 0, 1)
        gl.glClear(GL_COLOR_BUFFER_BIT)
        gl.glColorMask(True, True, True, True)

    def begin_parts(self):
        gl = self.gl
        gl.glDisable(GL_DEPTH_TEST)
        gl.glEnable(GL_BLEND)
        gl.glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA)
        self.part.bind()
        gl.glActiveTexture(0x84C0)
        self._set(self.part, "TEX", 0)
        self._set(self.part, "SWEEP", -9.0)
        self._set(self.part, "BLUR", 0.0)

    def draw_part(self, kind: int, x, y, w, h, colour=(1.0, 1.0, 1.0), alpha=1.0, tex: QOpenGLTexture | None = None, blur=0.0):
        if alpha <= 0.002:
            return
        if tex is not None:
            self.gl.glBindTexture(GL_TEXTURE_2D, tex.textureId())
        self._set(self.part, "KIND", float(kind))
        self._set(self.part, "BLUR", float(blur))
        self._set(self.part, "BOX", QVector4D(x, y, w, h))
        self._set(self.part, "TINT", QVector4D(*colour, alpha))
        self._draw(self.m_quad)

    def black(self, alpha: float):
        if alpha > 0:
            self.begin_parts()
            self.draw_part(4, 0, 0, 1, 1, (0.0, 0.0, 0.0), min(1.0, alpha))
            self.gl.glDisable(GL_BLEND)

    def paint_flat(self, texture: int, alpha: float):
        gl = self.gl
        gl.glDisable(GL_DEPTH_TEST)
        gl.glEnable(GL_BLEND)
        gl.glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
        self.flat.bind()
        gl.glActiveTexture(0x84C0)
        gl.glBindTexture(0x0DE1, texture)
        self._set(self.flat, "TEX", 0)
        self._set(self.flat, "ALPHA", alpha)
        self._draw(self.m_quad)
        gl.glDisable(GL_BLEND)

    def release(self):
        for mesh in (self.m_quad, self.m_box, self.m_dots, self.m_halos, self.m_fog, self.m_rings, self.m_strings,
                     self.m_solid, self.m_glass):
            mesh[0].destroy()
        for b in self.keep:
            b.destroy()


def premultiplied(img: QImage) -> QOpenGLTexture:
    """QOpenGLTexture would undo the multiplication; told it's something else, it leaves the bytes alone."""
    img = img.convertToFormat(QImage.Format_RGBA8888_Premultiplied).flipped(Qt.Vertical)
    raw = bytes(img.constBits())
    tex = QOpenGLTexture(QImage(raw, img.width(), img.height(), img.bytesPerLine(), QImage.Format_RGBA8888).copy())
    tex.setMinificationFilter(QOpenGLTexture.LinearMipMapLinear)
    tex.setMagnificationFilter(QOpenGLTexture.Linear)
    tex.setWrapMode(QOpenGLTexture.ClampToEdge)
    return tex


class Title:
    """The icon comes together, the name appears; then the icon's playhead becomes a beam and the rest goes."""

    NAME, PX, PAD = "Lyrelight", 200, 60

    def __init__(self, scene: Scene):
        self.s = scene
        folder = paths.assets_dir()
        self.parts = {}
        for name in ("tile", "right", "left", "head"):
            img = QImage(str(folder / f"title-{name}.png"))
            if not img.isNull():
                self.parts[name] = premultiplied(img)
        if len(self.parts) < 4:  # the whole icon then
            for t in self.parts.values():
                t.destroy()
            img = QImage(str(folder / "egplayer.png"))
            self.parts = {} if img.isNull() else {"tile": premultiplied(img)}
        f = QFont("Segoe UI Variable Display")
        f.setFamilies(["Segoe UI Variable Display", "Segoe UI"])
        f.setPixelSize(self.PX)
        f.setWeight(QFont.Light)
        fm = QFontMetricsF(f)
        self.letters = []  # texture, its width and height, where its middle is; all for a letter size of 1
        x = 0.0
        for ch in self.NAME:
            adv = fm.horizontalAdvance(ch)
            img = QImage(int(adv) + 2 * self.PAD, int(fm.height()) + 2 * self.PAD, QImage.Format_ARGB32_Premultiplied)
            img.fill(0)
            p = QPainter(img)
            p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
            path = QPainterPath()
            path.addText(self.PAD, self.PAD + fm.ascent(), f, ch)
            g = QLinearGradient(0, self.PAD, 0, self.PAD + fm.height())
            g.setColorAt(0, QColor("#ffffff"))
            g.setColorAt(1, QColor("#c9cfe4"))
            p.fillPath(path, g)
            p.end()
            self.letters.append((premultiplied(img), img.width() / self.PX, img.height() / self.PX, (x + adv / 2) / self.PX))
            x += adv + .055 * self.PX
        self.width = (x - .055 * self.PX) / self.PX

    def release(self):
        for t in (*self.parts.values(), *(a[0] for a in self.letters)):
            t.destroy()

    def paint(self, w: int, h: int, t: float, out: float, calm: bool):
        """t: seconds since it began; out: since it began to go (below 0: not yet)."""
        s, u = self.s, min(w / 1500, h / 900)
        s.begin_parts()

        def put(kind, x, y, ww, hh, *a, **k):  # in pixels, from the middle of the window
            s.draw_part(kind, 2 * x / w, 2 * y / h, ww / w, hh / h, *a, **k)
        push = 1.0 if calm else 1 + .030 * t / 3
        size, iy, ty = 300 * u * push, 96 * u, -190 * u
        if calm:
            k = smooth(t / .7) * (1 - smooth(out / .6) if out > 0 else 1)
            for name in ("tile", "right", "left", "head"):
                if name in self.parts:
                    put(0, 0, iy, size, size, alpha=k, tex=self.parts[name])
            self._word(put, ty, 118 * u, 1.0, lambda i: (k, 0.0, 0.0))
            s.gl.glDisable(GL_BLEND)
            return
        go = ramp(out, 0, .75)          # the icon and the name go
        leave = 1 - smooth(go)
        grow = 1 + 1.1 * go * go * go
        # light behind it all
        burst = ramp(t, .30, .46) * math.exp(-max(0.0, t - .46) * 2.1)
        put(1, 0, iy, size * 2.7, size * 2.7, (1.0, .40, .14), (.16 * ramp(t, .1, .7) + .26 * burst) * leave)
        put(1, 0, iy, size * 4.2, size * 2.6, (.16, .26, .75), .12 * ramp(t, .2, 1.0) * leave)
        # the line that comes down before the playhead
        line = ramp(t, 0, .16)
        put(3, 0, iy + h * .5 * (1 - out_expo(t / .34)), 26 * u, h * .62, (1.0, .80, .60), .75 * line * math.exp(-max(0.0, t - .20) * 5.5))
        # the icon
        a = out_expo((t - .12) / .5)
        blur = 4.2 * (1 - out_expo((t - .10) / .55)) + 3.5 * go * go
        if "tile" in self.parts:
            z = size * (1.16 - .16 * out_expo((t - .08) / .8)) * grow
            put(0, 0, iy, z, z, alpha=a * leave, tex=self.parts["tile"], blur=blur)
        for name, side in (("right", 1), ("left", -1)):
            if name in self.parts:
                k = out_back((t - .16) / .52)
                put(0, side * size * .62 * (1 - k) * .5 + side * size * .35 * go * go, iy, size * grow, size * grow, alpha=ramp(t, .16, .36) * leave,
                    tex=self.parts[name], blur=2.5 * (1 - ramp(t, .16, .5)) + 3 * go)
        # the streak, when the halves meet
        streak = ramp(t, .40, .50) * math.exp(-max(0.0, t - .50) * 2.3)
        wide = .35 + .65 * out_expo((t - .40) / .9)
        put(2, 0, iy, w * .95 * wide, 150 * u, (1.0, .58, .34), .62 * streak * leave)
        put(2, 0, iy, w * .60 * wide, 60 * u, (.45, .60, 1.0), .40 * streak * leave)
        # the name: wide apart and out of focus, then sharp
        spread = 1.0 + .26 * (1 - out_expo((t - .52) / 1.5)) + .012 * t + .55 * go * go
        s._set(s.part, "SWEEP", -1.1 + 2.6 * ramp(t, .95, 1.85))

        def letter(i):
            k = out_expo((t - .52 - .040 * i) / .60)
            return k * leave, 3.4 * (1 - k) + 3 * go, -14 * u * (1 - k)
        self._word(put, ty, 118 * u * (1 + .25 * go * go), spread, letter)
        s._set(s.part, "SWEEP", -9.0)
        # the playhead last; when all goes it stays, and stretches into a string of light
        if "head" in self.parts:
            k = out_expo((t - .06) / .40)
            put(0, 0, iy + size * .55 * (1 - k), size * grow, size * grow, alpha=ramp(t, .06, .22) * (1 - ramp(out, .05, .45)), tex=self.parts["head"], blur=2 * (1 - k))
        if out > 0:
            tall = size + (h * 1.25 - size) * out_expo(out / .55)
            tall *= 1 - smooth(ramp(out, .55, 1.05))
            beam = ramp(out, 0, .30) * (1 - ramp(out, .95, 1.10))
            put(3, 0, iy * (1 - smooth(out / .6)), (30 - 16 * ramp(out, 0, .8)) * u, tall, (.86, .90, 1.0), .9 * beam)
            point = ramp(out, .62, 1.0) * (1 - smooth(ramp(out, 1.0, 2.1)))
            put(1, 0, 0, (60 + 190 * ramp(out, .9, 2.1)) * u, (60 + 190 * ramp(out, .9, 2.1)) * u, (.80, .86, 1.0), .55 * point)
        s.gl.glDisable(GL_BLEND)

    def _word(self, put, y: float, px: float, spread: float, letter):
        for i, (tex, lw, lh, mid) in enumerate(self.letters):
            alpha, blur, dy = letter(i)
            put(0, (mid - self.width / 2) * px * spread, y + dy, lw * px, lh * px, alpha=alpha, tex=tex, blur=blur)


# ------------------------------------------------------------------------------------------------ the widget
def _on_battery() -> bool:
    class Status(ctypes.Structure):
        _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("percent", ctypes.c_ubyte), ("saver", ctypes.c_ubyte),
                    ("life", wintypes.DWORD), ("full", wintypes.DWORD)]
    s = Status()
    try:
        return bool(ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s))) and s.ac == 0
    except OSError:
        return False


class ScreenSaver(QOpenGLWidget):
    """Covers the whole window. start() goes from the picture to black, the title and the scene; stop() goes back."""

    ended = Signal()
    dark = Signal()      # all is black, and nothing is seen of what happens behind it
    clock = staticmethod(time.perf_counter)

    def __init__(self, window: QWidget):
        super().__init__(window)
        f = QSurfaceFormat(QSurfaceFormat.defaultFormat())
        f.setDepthBufferSize(24)
        f.setSamples(4)
        self.setFormat(f)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMouseTracking(True)
        self.setCursor(Qt.BlankCursor)
        self.setAttribute(Qt.WA_OpaquePaintEvent)   # it covers everything: nothing under it has to be drawn again with each of its pictures
        self.setAccessibleName("Screen saver")
        self.watched: list[float] = []
        self.on = False
        self.calm = False
        self.scale = 1.0
        self.error = ""
        self._scene: Scene | None = None
        self._title: Title | None = None
        self._speed = 1.0
        self._dives = False
        self._fbo: QOpenGLFramebufferObject | None = None
        self._before: QImage | None = None
        self._after: QImage | None = None
        self._tex: QOpenGLTexture | None = None
        self._tex_of = None
        self._t0 = self._stop_at = 0.0
        self._skip = 0.0             # where it begins
        self._awake0 = 0.0           # where it begins to end
        self._hold = 0               # at the end it stays black until there's a picture: 1 it will, 2 it does, 3 it has
        self._said = False
        self.intro = False           # only the title, and then the window
        self._out = INTRO_OUT        # when the title goes
        self._warm = 3
        self._slow = self._frames = 0
        self._last = 0.0
        self._timer = QTimer(self, timeout=self.update)
        self._timer.setTimerType(Qt.PreciseTimer)
        self.hide()

    # ---- from outside
    def start(self, picture: QPixmap | None, calm: bool = False, intro: bool = False):
        """Without a picture it begins with the title. intro: and after the title comes the window."""
        if self.on and not self._stop_at:
            return
        self._before, self._after = self._image(picture) if picture is not None else None, None
        self.calm, self.intro, self._out = calm, intro, INTRO_OUT
        self._said_window = False
        self._skip = 0.0 if picture is not None else TITLE - .12
        self._warm, self._stop_at, self._hold, self._said = 3, 0.0, 0, picture is None
        self._slow = self._frames = 0
        self.on = True
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self._timer.start(33 if calm or _on_battery() else 16)
        self.update()

    def stop(self, picture: QPixmap | None, quick: bool = False, hold: bool = False):
        """Into the middle, then fades to this picture and goes. Without one it goes at once; `hold`: the picture comes when all is dark."""
        if not self.on or self._stop_at:
            return
        if picture is None and not hold or self._scene is None and not self.error:
            self._gone()
            return
        now = self.clock()
        self._after, self._stop_at, self._speed = self._image(picture) if picture is not None else None, now, 2.2 if quick else 1.0
        self._dives = not self.calm and not self._warm and now - self._t0 > SCENE + 1.2 and not self.error
        self._hold = int(hold)
        self._awake0 = 0.0 if self._dives else SHOWS - (.42 if hold else 0.0)  # nothing to move through: it only fades
        self._timer.start(16)

    def wait(self):
        """The window had to do something while it was dark: the title begins now."""
        self._t0 = self.clock() - BLACK
        self._frames = 0

    def skip(self):
        """The title goes now."""
        now = self.clock() - self._t0 - self._skip
        if not self._warm and now < self._out:
            self._out = max(now, .3)
        else:
            self._gone()

    def hurry(self):
        """Woken twice: straight to the player."""
        if self._stop_at and self._hold != 3:
            self._stop_at = min(self._stop_at, self.clock() - (SHOWS - self._awake0 - (.1 if self._hold else 0.0)) / self._speed)

    def new_picture(self, picture: QPixmap):
        if self._stop_at or self.intro:
            self._after = self._image(picture)
        if self._stop_at and self._hold:
            self._hold, self._frames = 3, 0
            self._stop_at = self.clock() - (SHOWS - self._awake0) / self._speed

    @staticmethod
    def _image(picture: QPixmap) -> QImage:
        return picture.toImage().convertToFormat(QImage.Format_RGBA8888)

    def _gone(self):
        if not self.on:
            return
        self._timer.stop()
        self.on, self._stop_at, self.intro, self._hold = False, 0.0, False, 0
        self._before = self._after = None
        self.hide()
        self.ended.emit()

    def shutdown(self):
        self._timer.stop()
        self.on = False
        if self._scene is not None and self.context() is not None:
            self.makeCurrent()
            self._drop_texture()
            self._scene.release()
            if self._title is not None:
                self._title.release()
            self._scene = self._title = self._fbo = None
            self.doneCurrent()
        self.hide()

    # ---- drawing
    def phase(self, t: float) -> float:
        return (t / LOOP) % 1.0

    def paintGL(self):
        if self._scene is None and not self.error:
            try:
                scene = Scene(self.context().functions(), self.watched)
                self._title = Title(scene)
                self._scene = scene
            except Exception as e:  # graphics trouble: something simpler
                self.error = str(e) or "?"
        now = self.clock()
        if self._warm:  # the first pictures take longer: the graphics driver gets ready
            self._warm -= 1
            self._t0 = now - self._skip
        t = now - self._t0
        if self.intro:
            self._paint_intro(t - self._skip)
            return
        if t >= BLACK and not self._said:
            self._said = True
            QTimer.singleShot(0, self.dark.emit)
        awake = (now - self._stop_at) * self._speed + self._awake0 if self._stop_at else 0.0
        if self._hold in (1, 2) and awake >= SHOWS:
            if self._hold == 1:
                self._hold = 2
                QTimer.singleShot(0, self.dark.emit)
            if awake > WAKE + 3.0:      # nobody has one
                QTimer.singleShot(0, self._gone)
            awake = SHOWS
        elif awake >= WAKE:
            QTimer.singleShot(0, self._gone)
        if self._scene is None:
            self._paint_simple(t, awake)
            return
        dpr = self.devicePixelRatioF()
        w, h = max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr))
        self._measure(now)
        scene, target = self._scene, self.defaultFramebufferObject()
        if t >= SCENE:
            since = t - SCENE
            p = self.phase(t / 2 if self.calm else t)
            look = (p, 1.0 if self.calm else since / ARRIVE, 1.0 if self.calm else ramp(since, .1, 5.0), smooth(since / 2.0), self.calm,
                    awake if self._dives and awake else -1.0, since)
            if self.scale < 1:
                sw, sh = max(1, round(w * self.scale)), max(1, round(h * self.scale))
                if self._fbo is None or self._fbo.width() != sw or self._fbo.height() != sh:
                    self._fbo = QOpenGLFramebufferObject(sw, sh, QOpenGLFramebufferObject.Depth)
                self._fbo.bind()
                scene.paint(sw, sh, *look)
                gl = scene.gl
                gl.glBindFramebuffer(0x8D40, target)
                gl.glViewport(0, 0, w, h)
                gl.glBindTexture(GL_TEXTURE_2D, self._fbo.texture())
                gl.glTexParameteri(GL_TEXTURE_2D, 0x2801, 0x2601)
                gl.glTexParameteri(GL_TEXTURE_2D, 0x2800, 0x2601)
                scene.paint_flat(self._fbo.texture(), 1.0)
            else:
                scene.paint(w, h, *look)
            scene.black(1 - smooth(since / (1.5 if self.calm else .9)))
        else:
            scene.gl.glViewport(0, 0, w, h)
            scene.gl.glClearColor(0, 0, 0, 1)
            scene.gl.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        if t < BLACK and self._before is not None:
            scene.paint_flat(self._picture(self._before).textureId(), 1 - smooth(t / BLACK))
        elif self._before is not None:
            self._before = None
            self._drop_texture()
        if TITLE <= t < SCENE + 2.2:
            self._title.paint(w, h, t - TITLE, t - SCENE, self.calm)
        if awake and self._hold:
            scene.black(smooth((awake - SHOWS + .42) / .40))
        elif awake and self._dives:
            scene.black(.90 * smooth((awake - SHOWS + .42) / .50))
        if awake and self._after is not None:
            scene.paint_flat(self._picture(self._after).textureId(), smooth((awake - SHOWS) / (WAKE - SHOWS)))
        if self._tex is not None:
            self._tex.release()
        scene.flat.release()
        scene.solid()

    def _paint_intro(self, t: float):
        """The title; then the black opens from its beam of light, and the window is there."""
        dpr = self.devicePixelRatioF()
        w, h = max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr))
        if t > self._out - .42 and not self._said_window:      # while it hardly moves
            self._said_window = True
            QTimer.singleShot(0, self.dark.emit)
        opens, takes = (.10, .60) if self.calm else (INTRO_OPENS, INTRO_TAKES)
        out = t - self._out
        if out > opens and self._after is None:     # the window isn't ready
            self._out, out = t - opens, opens
            if t > 9.0:
                QTimer.singleShot(0, self._gone)
        x = max(0.0, min(1.0, (out - opens) / takes))
        if x >= 1:
            QTimer.singleShot(0, self._gone)
        scene = self._scene
        tex = self._picture(self._after).textureId() if self._after is not None and scene is not None else 0
        if scene is None:
            self._paint_simple(t + self._skip if out <= 0 else min(t, SCENE - .1), SHOWS + x * (WAKE - SHOWS) if x else 0.0)
            return
        gl = scene.gl
        gl.glViewport(0, 0, w, h)
        gl.glClearColor(0, 0, 0, 1)
        gl.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        self._title.paint(w, h, t, out if out > 0 else -1.0, self.calm)
        if x > 0 and tex:
            if self.calm:
                scene.paint_flat(tex, smooth(x))
            else:
                k = x * x * x * (x * (6 * x - 15) + 10)
                half = max(1, round(w * .5 * k * 1.02))
                gl.glEnable(GL_SCISSOR_TEST)
                gl.glScissor(w // 2 - half, 0, 2 * half, h)
                scene.paint_flat(tex, 1.0)
                scene.black(.55 * (1 - smooth(x * 1.15)))
                gl.glDisable(GL_SCISSOR_TEST)
                edge, u = (1 - x) ** .7 * smooth(x / .10), min(w / 1500, h / 900)
                scene.begin_parts()
                for side in (-1, 1):
                    at = side * 2 * half / w
                    scene.draw_part(1, at, 0, 260 * u / w, 1.25, (.95, .45, .20), .20 * edge)
                    scene.draw_part(1, at, 0, 120 * u / w, 1.10, (.40, .55, 1.0), .24 * edge)
                    scene.draw_part(3, at, 0, 22 * u / w, 1.30, (.88, .92, 1.0), .95 * edge)
                gl.glDisable(GL_BLEND)
        if self._tex is not None:
            self._tex.release()
        scene.flat.release()
        scene.solid()

    _said_window = False

    def _picture(self, img: QImage) -> QOpenGLTexture:
        if self._tex_of is not img:
            self._drop_texture()
            self._tex = QOpenGLTexture(img.flipped(Qt.Vertical))
            self._tex.setMinificationFilter(QOpenGLTexture.LinearMipMapLinear)
            self._tex.setMagnificationFilter(QOpenGLTexture.Linear)
            self._tex.setWrapMode(QOpenGLTexture.ClampToEdge)
            self._tex_of = img
        return self._tex

    def _drop_texture(self):
        if self._tex is not None:
            self._tex.destroy()
        self._tex = self._tex_of = None

    def _measure(self, now: float):
        """A slow graphics card gets a coarser picture."""
        dt, self._last = now - self._last, now
        if not self._frames:
            self._frames = 1
            return
        self._frames += 1
        self._slow += dt > 1.9 * self._timer.interval() / 1000 and dt < .5
        if self._frames >= 90:
            if self._slow > 50 and self.scale > .5:
                self.scale -= .25
            self._frames, self._slow = 1, 0

    def _paint_simple(self, t: float, awake: float):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        W, H, ph = self.width(), self.height(), self.phase(t)
        p.fillRect(self.rect(), Qt.black)
        if t >= SCENE:
            show = smooth((t - SCENE) / 2.5)
            p.setOpacity(show)
            g = QLinearGradient(0, 0, 0, H)
            g.setColorAt(0, QColor("#05070f"))
            g.setColorAt(.6, QColor("#101a38"))
            g.setColorAt(1, QColor("#05070f"))
            p.fillRect(self.rect(), g)
            p.setPen(Qt.NoPen)
            for n in range(7):
                x, y, z = orb(n, ph)
                c, r = QPointF(W / 2 + x / 14 * W, H * .62 - y / 8 * H), H * (.05 + .012 * (z + 7))
                rg = QRadialGradient(c, r)
                col = QColor.fromRgbF(*COLOURS[n])
                col.setAlphaF(.55)
                rg.setColorAt(0, col)
                col.setAlphaF(0)
                rg.setColorAt(1, col)
                p.setBrush(rg)
                p.drawEllipse(c, r, r)
        if t < BLACK and self._before is not None:
            p.setOpacity(1 - smooth(t / BLACK))
            p.drawImage(QRectF(0, 0, W, H), self._before)
        elif t >= BLACK:
            self._before = None
        if TITLE <= t < SCENE + 1:
            p.setOpacity(smooth((t - TITLE) / .7) * (1 - smooth((t - SCENE) / .8)))
            icon, size = QImage(str(paths.assets_dir() / "egplayer.png")), H * .27
            p.drawImage(QRectF(W / 2 - size / 2, H * .40 - size / 2, size, size), icon)
            f = QFont("Segoe UI")
            f.setPixelSize(max(8, int(H * .10)))
            f.setWeight(QFont.Light)
            p.setFont(f)
            p.setPen(QColor("#ffffff"))
            p.drawText(QRectF(0, H * .58, W, H * .18), Qt.AlignCenter, Title.NAME)
        if awake and self._hold:
            p.setOpacity(smooth((awake - SHOWS + .42) / .40))
            p.fillRect(self.rect(), Qt.black)
        if awake and self._after is not None:
            p.setOpacity(smooth((awake - SHOWS) / (WAKE - SHOWS)))
            p.drawImage(QRectF(0, 0, W, H), self._after)
        p.end()


# ------------------------------------------------------------------------------------------------ when it starts and ends
def idle_seconds() -> float:
    """How long keyboard and mouse have been still."""
    class Info(ctypes.Structure):
        _fields_ = [("size", wintypes.UINT), ("tick", wintypes.DWORD)]
    i = Info(ctypes.sizeof(Info), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(i)):
        return 0.0
    return ((ctypes.windll.kernel32.GetTickCount() - i.tick) & 0xFFFFFFFF) / 1000


WAITS = (0.5, 1, 2, 3, 5, 10)   # minutes
INTROS = ("short", "long", "off")
INTRO_WORLD = 4900           # ms until the long one opens into the window
PAUSED_WAIT = 5.0            # minutes
MOVIE_WAIT = 7.0             # seconds after the last film, in movie mode
MOVIE_AGAIN = 20.0           # seconds without the mouse moving, once it was woken there


class SaverControl(QObject):
    """Watches for the moment. `state()` says what the player does: "playing", "music" (that plays), "opening", "paused", "idle"
    (nothing open, or it has ended), "over" (the same in movie mode), or "" (not now)."""

    woken = Signal()

    BUSY = ("", "playing", "music", "opening")
    MEDIA = {Qt.Key_VolumeUp, Qt.Key_VolumeDown, Qt.Key_VolumeMute, Qt.Key_MediaPlay, Qt.Key_MediaStop, Qt.Key_MediaPrevious, Qt.Key_MediaNext,
             Qt.Key_MediaPause, Qt.Key_MediaTogglePlayPause}
    INPUT = {QEvent.KeyPress, QEvent.ShortcutOverride, QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.Wheel, QEvent.TouchBegin,
             QEvent.DragEnter, QEvent.ContextMenu, QEvent.TabletPress}
    AFTER = INPUT | {QEvent.KeyRelease, QEvent.MouseButtonRelease, QEvent.TouchEnd, QEvent.TouchUpdate}

    def __init__(self, window: QWidget, qs, state, touched, snapshot, watched, fill=lambda on: None, stage=lambda asked: None):
        """fill(True): the window takes the whole screen. stage(asked): what makes the Stage its own screen saver, if that's what shows."""
        super().__init__(window)
        self.window, self.qs, self.state, self.touched, self.snapshot, self.watched = window, qs, state, touched, snapshot, watched
        self.fill_window, self.stage = fill, stage
        self.fill = bool(qs.value("saver/fill", True, type=bool))
        self.intro_kind = str(qs.value("saver/intro", "short"))
        if self.intro_kind not in INTROS:
            self.intro_kind = "short"
        self._fills = False
        self.bare = None                    # the Stage, while it's without its controls
        self.on = bool(qs.value("saver/on", True, type=bool))
        self.paused = bool(qs.value("saver/paused", True, type=bool))
        self.wait = float(qs.value("saver/wait", 2.0, type=float))
        if self.wait not in WAITS:
            self.wait = 2.0
        self.saver: ScreenSaver | None = None
        self.idle = idle_seconds
        self.now = time.monotonic
        self._since = ("", self.now())      # what the player does, and since when
        self._woken = -1e9
        self._began_in = ""
        self._ending = 0.0
        self._from = QPoint()
        self._quiet_until = 0.0
        self._timer = QTimer(self, interval=1000, timeout=self._tick)
        self._timer.start()
        window.installEventFilter(self)
        QApplication.instance().applicationStateChanged.connect(self._app_state)

    def front(self) -> bool:
        """Lyrelight is the window last chosen, and no other program's window is above it on its monitor."""
        return infront.in_front(int(self.window.winId()))

    def _app_state(self, state):
        if state != Qt.ApplicationActive and self.showing:
            QTimer.singleShot(250, self._other_chosen)

    def _other_chosen(self):
        """Another program has been chosen meanwhile: it's for that one now."""
        if self.showing and QApplication.applicationState() != Qt.ApplicationActive and not infront.chosen_last(int(self.window.winId())):
            self.end(quick=True)

    @property
    def showing(self) -> bool:
        return self.bare is not None or self.saver is not None and self.saver.on

    @property
    def ending(self) -> bool:
        return self.bare.ending if self.bare is not None else bool(self.saver is not None and self.saver._stop_at)

    def set(self, key: str, value):
        setattr(self, key, value)
        self.qs.setValue(f"saver/{key}", value)
        if key == "on" and not value:
            self.end()

    def set_intro(self, kind: str):
        self.intro_kind = kind
        self.qs.setValue("saver/intro", kind)

    def due(self) -> bool:
        what, since = self._since
        if not self.on or what in self.BUSY and not (what == "music" and self.stage(False) is not None):
            return False
        now = self.now()
        if what == "over":  # movie mode, and the films are over: whatever happens in other programs
            still = now - max(self.touched(), self._woken)
            return now - since >= MOVIE_WAIT and still >= (MOVIE_AGAIN if self._woken > since else MOVIE_WAIT / 2) and self.front()
        idle = self.idle()
        wait = PAUSED_WAIT if what == "paused" else self.wait
        if what == "paused" and not self.paused:
            return False
        return now - since >= wait * 60 and idle >= wait * 60 and self.front()

    def _tick(self):
        what = self.state()
        if what != self._since[0]:
            self._since = (what, self.now())
        if self.showing:
            if what != self._began_in and what in self.BUSY and not (what == "opening" and self._began_in == "music") and not (
                    what == "music" and self.bare is not None):
                self.end(quick=True)  # a film, or a question; but one song may follow another
        elif self.due():
            self.begin()

    def begin(self, asked: bool = False):
        """Now. Asked for, also while something plays (the window has paused a film; music goes on)."""
        w = self.window
        if self.showing or not w.isVisible() or w.isMinimized():
            return
        stage = self.stage(asked)
        if stage is None and not asked and self.state() in ("playing", "music"):
            return
        self._began_in = self.state()
        self._fills = self.fill and not w.isFullScreen()      # by itself it starts only in front of everything: see front()
        self._from = w.cursor().pos()
        self._quiet_until = self.now() + .6
        if stage is not None:
            self.bare = stage
            stage.ended.connect(self._ended)
            stage.begin(self._fills)
        else:
            self._make()
            self.saver.start(self.snapshot(), access.calm())
        power.keep_awake("saver", system=True, display=True)  # neither the screen nor the PC goes to sleep meanwhile
        QApplication.instance().installEventFilter(self)
        access.announce(w, "Screen saver")

    def _make(self):
        if self.saver is None:
            self.saver = ScreenSaver(self.window)
            self.saver.ended.connect(self._ended)
            self.saver.dark.connect(self._dark)
        self.saver.watched = self.watched()

    def intro(self):
        """When the program has started: its title, and then the window."""
        if self.showing or self.intro_kind == "off":
            return
        self._make()
        self._began_in = "idle"
        self._fills = False
        self._quiet_until = self.now()
        self.saver.start(None, access.calm(), self.intro_kind == "short" or access.calm())
        QApplication.instance().installEventFilter(self)
        QTimer.singleShot(12000, self._intro_over)      # whatever may have happened to it
        if not self.saver.intro:
            QTimer.singleShot(INTRO_WORLD, self._intro_over)

    def _intro_over(self):
        if self.introducing and self.saver.on and not self.saver._stop_at:
            self.saver._gone() if self.saver.intro else self.end()

    @property
    def introducing(self) -> bool:
        """The program's title, not the screen saver."""
        return self.saver is not None and self.saver.on and (self.saver.intro or self._quick_start)

    @property
    def _quick_start(self) -> bool:
        return self.saver._skip > 0

    def _dark(self):
        """The saver is black."""
        s = self.saver
        if s.intro:
            s.new_picture(self.snapshot())
        elif s._stop_at:
            if s._hold == 2:
                self._unfill()
                s.new_picture(self.snapshot())
        elif self._fills:
            self._from = self.window.cursor().pos()
            self.fill_window(True)
            s.setGeometry(self.window.rect())
            s.raise_()
            s.wait()

    def _unfill(self):
        if self._fills:
            self._fills = False
            self.fill_window(False)
            if self.saver is not None and self.saver.on:
                self.saver.setGeometry(self.window.rect())

    def end(self, at_once: bool = False, quick: bool = False):
        if not self.showing:
            return
        if self.bare is not None:
            if not self.bare.ending:
                self._woken = self._ending = self.now()
            self.bare.end(at_once)
            return
        if at_once:
            self.saver._gone()
            return
        if self.saver.intro:
            if quick:
                self.saver._gone()
            elif self.now() - self._ending > .25:
                self._ending = self.now()
                self.saver.skip()
            return
        if self.saver._stop_at:
            return
        self._woken = self._ending = self.now()
        self.saver.stop(None if self._fills else self.snapshot(), quick, self._fills)
        if quick and not self._fills:  # a film has begun: not the picture from before it
            QTimer.singleShot(220, self._fresh)

    def _fresh(self):
        if self.showing and self.bare is None and self.saver._stop_at:
            self.saver.new_picture(self.snapshot())

    def left(self):
        """The window shows something else now."""
        if self.bare is not None:
            self.end(True)
        elif self._fills and self.showing:
            self._unfill()

    def check(self):
        """Something about the player has changed: no need to wait for the next second."""
        if self.showing:
            self._tick()

    def _ended(self):
        power.keep_awake("saver")
        QApplication.instance().removeEventFilter(self)
        if self.bare is not None:
            self.bare.ended.disconnect(self._ended)
            self.bare = None
            self._fills = False
        self._unfill()
        self._woken = self.now()
        self.woken.emit()

    def shutdown(self):
        self._timer.stop()
        if self.bare is not None:
            self.bare.end(True)
        power.keep_awake("saver")
        QApplication.instance().removeEventFilter(self)
        if self.saver is not None:
            self.saver.shutdown()
            self._unfill()

    def eventFilter(self, o, e):
        t = e.type()
        if o is self.window and self.showing:
            if t == QEvent.Resize:
                if self.bare is not None:
                    self.bare.resized()
                else:
                    self.saver.setGeometry(self.window.rect())
                    self.saver.raise_()
            elif t in (QEvent.Hide, QEvent.Close) or t == QEvent.WindowStateChange and self.window.isMinimized():
                self.end(True)
                return False
        if not self.showing:
            return False
        if t == QEvent.MouseMove:
            if not self.introducing and self.now() > self._quiet_until and (e.globalPosition().toPoint() - self._from).manhattanLength() > 14:
                self.end()
            return True
        if t in (QEvent.KeyPress, QEvent.KeyRelease, QEvent.ShortcutOverride) and e.key() in self.MEDIA:
            return False  # louder, quieter, the next song: no reason to end it
        if t in (QEvent.KeyPress, QEvent.ShortcutOverride) and e.isAutoRepeat() or t == QEvent.MouseButtonDblClick and self.now() < self._quiet_until:
            e.accept()  # what brought it here is still being held down, or was clicked twice
            return True
        if t in self.AFTER:
            if t in self.INPUT and t != QEvent.ShortcutOverride or t == QEvent.ShortcutOverride and not self.ending:
                if self.ending and self.now() - self._ending > .25:
                    (self.bare or self.saver).hurry()
                self.end()
            if t == QEvent.ShortcutOverride:
                e.accept()
            return t != QEvent.DragEnter  # the first key or click only wakes
        return False
