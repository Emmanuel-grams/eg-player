"""Draws the app icon and writes everything made from it:

    assets/egplayer.ico / .svg / .png               the icon (dark)
    assets/egplayer-light.ico / .svg / .png         the same on orange, for Windows' light mode
    assets/title-*.png                              its parts, for the screen saver's title

Run it only when the design changes; the results are committed, so a normal build doesn't need it. The
artwork uses SVG filters, so Microsoft Edge (or Chrome) renders it, headless.

64 px and up use the full artwork. Smaller sizes are drawn separately, on whole pixels and with less
detail, because the full artwork turns to mush there.
"""
import math
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QGuiApplication, QImage

ASSETS = Path(__file__).resolve().parent.parent / "assets"
SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)

# Per size, in pixels: tile inset, triangle (left, top, right, bottom), playhead line (left, right edge),
# gap beside the line, handle (width, top, height), bottom of the line, triangle corner radius
SMALL = {
    16: (0, (2, 2.5, 14.5, 13.5), (7, 9), 1, (6, 1, 5), 15, 1.2),
    20: (0, (3, 3.5, 18, 16.5), (9, 11), 1, (8, 1, 6), 19, 1.5),
    24: (0, (4, 4.5, 21.5, 19.5), (11, 13), 1, (8, 2, 6), 22, 1.8),
    32: (1, (6, 6, 28.5, 26), (15, 18), 1, (9, 3, 8), 29, 2.4),
    40: (1, (8, 8, 35, 32), (19, 22), 1, (11, 4, 9), 36, 3),
    48: (2, (11, 10, 41.5, 38), (23, 26), 1, (11, 5, 9), 43, 3.6),
}


def f(v):
    return f"{v:.2f}".rstrip("0").rstrip(".")


def tile_path(inset=12.0, r=56.0):
    """Rounded square with continuous-curvature corners."""
    w = 256 - 2 * inset
    curve = [(1.52866483, 0), (1.08849323, 0), (.86840689, 0), (.66993427, .065496), (.63149399, .074911),
             (.37282392, .16905899), (.16905899, .37282392), (.074911, .63149399), (0, .86840689), (0, 1.08849323),
             (0, 1.52866483)]

    def corner(turns):
        out = []
        for dx, dy in curve:
            x, y = w / 2 - dx * r, dy * r - w / 2
            for _ in range(turns):
                x, y = -y, x
            out.append(f"{f(x + 128)} {f(y + 128)}")
        return "L{} C{} {} {} L{} C{} {} {} C{} {} {}".format(*out)
    return "M" + " ".join(corner(k) for k in range(4))[1:] + " Z"


def poly(pts):
    """Polygon with a radius per corner: (x, y, r)."""
    out = []
    for i, (x, y, r) in enumerate(pts):
        (x0, y0, _), (x1, y1, _) = pts[i - 1], pts[(i + 1) % len(pts)]
        ax, ay, bx, by = x0 - x, y0 - y, x1 - x, y1 - y
        la, lb = math.hypot(ax, ay), math.hypot(bx, by)
        ang = math.acos(max(-1, min(1, (ax * bx + ay * by) / la / lb)))
        d = min(r / math.tan(ang / 2), la * .49, lb * .49)
        r = d * math.tan(ang / 2)
        out.append(f"{'L' if out else 'M'}{f(x + ax / la * d)} {f(y + ay / la * d)} A{f(r)} {f(r)} 0 0 "
                   f"{1 if ax * by - ay * bx < 0 else 0} {f(x + bx / lb * d)} {f(y + by / lb * d)}")
    return " ".join(out) + " Z"


def split_play(x1, y1, x2, y2, a, b, r, rc):
    """The play triangle's part left of x=a and its part right of x=b."""
    m, k = (y1 + y2) / 2, (y2 - y1) / 2 / (x2 - x1)
    ya, yb = y1 + (a - x1) * k, y1 + (b - x1) * k
    return (poly([(x1, y1, r), (a, ya, rc), (a, 2 * m - ya, rc), (x1, y2, r)]),
            poly([(b, yb, rc), (x2, m, r), (b, 2 * m - yb, rc)]))


def playhead(left, right, top, bottom, w, h, r):
    """The timeline's playhead: handle + line as one outline."""
    c, half, tip = (left + right) / 2, w / 2, (right - left) / 2 * .98
    return poly([(c - half, top, r), (c + half, top, r), (c + half, top + h * .52, r * .8), (right, top + h, r * .25),
                 (right, bottom, tip), (left, bottom, tip), (left, top + h, r * .25), (c - half, top + h * .52, r * .8)])


class Svg:
    def __init__(self, uid):
        self.uid, self.defs, self.n = uid, "", 0

    def _add(self, tag, attrs, inner):
        self.n += 1
        self.defs += f'<{tag} id="{self.uid}{self.n}" {attrs}>{inner}</{tag}>'
        return f"url(#{self.uid}{self.n})"

    @staticmethod
    def _stops(stops):
        return "".join(f'<stop offset="{o}" stop-color="{c}" stop-opacity="{(a or [1])[0]}"/>' for o, c, *a in stops)

    def linear(self, stops, x1, y1, x2, y2):
        return self._add("linearGradient", f'gradientUnits="userSpaceOnUse" x1="{f(x1)}" y1="{f(y1)}" x2="{f(x2)}" y2="{f(y2)}"',
                         self._stops(stops))

    def radial(self, stops, cx, cy, r):
        return self._add("radialGradient", f'gradientUnits="userSpaceOnUse" cx="{cx}" cy="{cy}" r="{r}"', self._stops(stops))

    def clip(self, inner):
        return self._add("clipPath", "", inner)

    def blur(self, sd):
        return self._add("filter", 'filterUnits="userSpaceOnUse" x="-60" y="-60" width="376" height="376" '
                         'color-interpolation-filters="sRGB"', f'<feGaussianBlur stdDeviation="{sd}"/>')

    def bevel(self, lo, hi_op, lo_op, sh, shc="#000", d=1.0, sdy=6, sblur=7):
        """Lit top edge, shaded bottom edge and two drop shadows (contact + ambient)."""
        def edge(dx, dy, color, op, name):
            return (f'<feOffset in="b" dx="{f(dx)}" dy="{f(dy)}" result="o"/><feComposite in="SourceAlpha" in2="o" '
                    f'operator="out" result="m"/><feFlood flood-color="{color}" flood-opacity="{op}"/>'
                    f'<feComposite in2="m" operator="in" result="{name}"/>')

        def shadow(blur, dy, op, name):
            return (f'<feGaussianBlur in="SourceAlpha" stdDeviation="{blur}"/><feOffset dy="{dy}" result="s"/>'
                    f'<feFlood flood-color="{shc}" flood-opacity="{op:.2f}"/><feComposite in2="s" operator="in" result="{name}"/>')
        return self._add(
            "filter", 'filterUnits="userSpaceOnUse" x="-40" y="-40" width="336" height="336" color-interpolation-filters="sRGB"',
            f'<feGaussianBlur in="SourceAlpha" stdDeviation="{f(1.3 * d)}" result="b"/>'
            + edge(.6 * d, 2.4 * d, "#fff", hi_op, "hi") + edge(-.6 * d, -3.12 * d, lo, lo_op, "lo")
            + shadow(sblur, sdy, sh, "sa") + shadow(1.6, 1.6, sh * .7, "sb")
            + '<feMerge>' + "".join(f'<feMergeNode in="{n}"/>' for n in ("sa", "sb", "SourceGraphic", "lo", "hi")) + '</feMerge>')


PARTS = ("tile", "right", "left", "head")


def draw(size, light=False, uid="a", parts=PARTS):
    """SVG source of the icon as it should look at this size. Without some of its parts: the others, on nothing."""
    s = Svg(uid)
    small = SMALL.get(size)
    u = 256 / size
    if small:
        inset, box, line, gap, (hw, htop, hh), bottom, r = small
        x1, y1, x2, y2 = (v * u for v in box)
        ll, lr = line[0] * u, line[1] * u
        cut_l, cut_r = ll - gap * u, lr + gap * u
        left, right = split_play(x1, y1, x2, y2, cut_l, cut_r, r * u, .35 * u)
        head = playhead(ll, lr, htop * u, bottom * u, hw * u, hh * u, .9 * u)
        top, bot, inset = htop * u, bottom * u, inset * u
        tile = tile_path(inset, 56 if size > 24 else 52)
    else:
        x1, y1, x2, y2, inset = 72, 54, 212, 202, 12
        left, right = split_play(x1, y1, x2, y2, 121.5, 142.5, 18, 4)
        head = playhead(127, 137, 28, 228, 46, 42, 7)
        top, bot = 28, 228
        tile = tile_path()
    fx = size >= 32  # bevels and shadows need room

    def filt(*a, **k):
        return f'filter="{s.bevel(*a, **k)}"' if fx else ""

    b = ""
    if light:
        b += f'<path d="{tile}" fill="{s.linear([(0, "#ffb066"), (.45, "#ff7a3d"), (1, "#e23a1c")], 60, 6, 196, 250)}"/>'
        b += f'<path d="{tile}" fill="{s.radial([(0, "#fff", .22), (1, "#fff", 0)], 84, 0, 180)}"/>'
        rim = s.linear([(0, "#fff", .75), (.4, "#fff", .16), (.7, "#fff", .06), (1, "#fff", .34)], 40, 10, 216, 246)
        b += f'<path d="{right}" fill="#fff" opacity="{.5 if small else .42}"/>'
        b += f'<path d="{left}" fill="{s.linear([(0, "#fff"), (1, "#ffeadf")], 128, y1, 128, y2)}" {filt("#e9b79f", 1, .6, .42, "#8a1e00")}/>'
        b += (f'<path d="{head}" fill="{s.linear([(0, "#3a3a41"), (1, "#17171a")], 128, top, 128, bot)}" '
              f'{filt("#000", .35, .4, .4, "#7a1a00", d=.7, sdy=3, sblur=4)}/>')
    else:
        if "tile" in parts:
            b += f'<path d="{tile}" fill="{s.linear([(0, "#3a3a41"), (.45, "#222226"), (1, "#131315")], 128, 10, 128, 246)}"/>'
            b += f'<path d="{tile}" fill="{s.radial([(0, "#fff", .10), (1, "#fff", 0)], 96, 0, 190)}"/>'
        rim = s.linear([(0, "#fff", .62), (.35, "#fff", .16), (.65, "#fff", .10), (1, "#fff", .34)] if not small else
                       [(0, "#fff", .5), (.4, "#fff", .22), (.7, "#fff", .18), (1, "#fff", .34)], 40, 10, 216, 246)
        if fx and "tile" in parts:
            b += f'<ellipse cx="112" cy="134" rx="62" ry="66" fill="#ff6a2b" opacity=".30" filter="{s.blur(26)}"/>'
        grey = [(0, "#8d8d98"), (1, "#5a5a64")] if not small else [(0, "#a0a0ab"), (1, "#74747f")]
        if "right" in parts:
            b += f'<path d="{right}" fill="{s.linear(grey, 128, 70, 128, 190)}" {filt("#000", .35, .45, .45)}/>'
        if "left" in parts:
            b += (f'<path d="{left}" fill="{s.linear([(0, "#ffb070"), (.45, "#ff7a3d"), (1, "#ee4a1c")], 90, y1, 150, y2)}" '
                  f'{filt("#8a1e00", .75, .55, .5)}/>')
        if "head" in parts:
            b += (f'<path d="{head}" fill="{s.linear([(0, "#fff"), (1, "#c4c4cd" if not small else "#dcdce2")], 128, top, 128, bot)}" '
                  f'{filt("#5c5c68", .9, .5, .55, d=.7, sdy=3, sblur=4)}/>')
    if "tile" in parts:
        b += f'<path d="{tile}" fill="none" stroke="{rim}" stroke-width="{f(max(6, 2 * u * (.75 if size > 24 else .9)))}"/>'
    clip = s.clip(f'<path d="{tile}"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 256 256">'
            f'<defs>{s.defs}</defs><g clip-path="{clip}">{b}</g></svg>')


def browser():
    for base in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", ""), os.environ.get("LOCALAPPDATA", "")):
        for exe in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            if base and os.path.exists(os.path.join(base, exe)):
                return os.path.join(base, exe)
    sys.exit("Microsoft Edge or Chrome is needed to render the icon")


def render(jobs):
    """{key: (svg, size)} -> {key: QImage}, all drawn on one transparent page."""
    html, rects, x, y, row = "", {}, 0, 0, 0
    width = 1100
    for key, (svg, size) in jobs.items():
        if x + size > width:
            x, y, row = 0, y + row + 8, 0
        html += f'<div style="position:absolute;left:{x}px;top:{y}px;line-height:0">{svg}</div>'
        rects[key] = (x, y, size)
        x, row = x + size + 8, max(row, size)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        page, shot = Path(tmp, "icons.html"), Path(tmp, "icons.png")
        page.write_text(f"<!doctype html><meta charset=utf-8><style>body{{margin:0}}</style>{html}", encoding="utf-8")
        subprocess.run([browser(), "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars",
                        f"--user-data-dir={Path(tmp, 'profile')}", "--force-device-scale-factor=1",
                        "--default-background-color=00000000", f"--window-size={width},{y + row}",
                        f"--screenshot={shot}", page.as_uri()], check=True, timeout=120,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        img = QImage(str(shot))
    if img.isNull():
        sys.exit("the browser produced no image")
    return {k: img.copy(rx, ry, n, n).convertToFormat(QImage.Format_ARGB32) for k, (rx, ry, n) in rects.items()}


def png(img):
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def write_ico(path, images):
    blobs = [(i.width(), png(i)) for i in images]
    out, offset = struct.pack("<HHH", 0, 1, len(blobs)), 6 + 16 * len(blobs)
    for n, data in blobs:
        out += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    path.write_bytes(out + b"".join(d for _, d in blobs))


def main():
    QGuiApplication.instance() or QGuiApplication(["draw_icon", "-platform", "offscreen"])
    jobs = {(light, n): (draw(n, light, f"{'l' if light else 'd'}{n}_"), n)
            for light in (False, True) for n in SIZES + (512,)}
    jobs |= {part: (draw(512, False, f"p{part}_", (part,)), 512) for part in PARTS}
    images = render(jobs)
    for part in PARTS:
        images[part].save(str(ASSETS / f"title-{part}.png"))
    for light in (False, True):
        name = "egplayer-light" if light else "egplayer"
        write_ico(ASSETS / f"{name}.ico", [images[light, n] for n in SIZES])
        images[light, 512].save(str(ASSETS / f"{name}.png"))
        (ASSETS / f"{name}.svg").write_text(draw(512, light, "e"), encoding="utf-8")
        print("wrote", ASSETS / f"{name}.ico")


if __name__ == "__main__":
    main()
