"""Movie mode's enhancements: the settings, and how they reach the player. The normal player stays untouched unless
"use in the normal player too" is on; the editor and exports are never affected."""
from __future__ import annotations

import hashlib
import re
import subprocess
import threading
from collections import Counter

from PySide6.QtCore import QObject, QSettings, QTimer, Signal

from . import access, media, paths
from .equalizer import Equalizer

DEFAULTS: dict[str, object] = {
    # sound
    "night": "off", "voices": "off", "headphones": False, "device": "auto", "passthrough": False,
    # picture
    "preset": "original", "brightness": 0, "contrast": 0, "saturation": 0, "gamma": 0, "warmth": 0,
    "deband": "off", "sharpen": 0, "grain": 0, "fit": "whole", "glow": 0, "hdr": "auto", "motion": "off", "deinterlace": True,
    # comfort
    "dim": 0, "smart_subs": True, "skip_intro": "button", "skip_credits": "button", "still": True, "remember_queue": True,
    "everywhere": False, "media_controls": True,
}
PICTURE = ("brightness", "contrast", "saturation", "gamma", "warmth", "deband", "sharpen", "grain")
PRESETS: dict[str, dict] = {
    "original": {},
    "cinema": {"warmth": 12, "contrast": 2, "deband": "light"},
    "bright": {"gamma": 12, "contrast": 7, "saturation": 8, "sharpen": 12},
    "night": {"brightness": -3, "contrast": -6, "gamma": 4, "warmth": 48, "deband": "light"},
    "restore": {"saturation": 6, "contrast": 3, "deband": "strong", "sharpen": 45},
}
DEBAND = {"light": (1, 35, 16, 6), "strong": (3, 60, 20, 14)}  # iterations, threshold, range, grain


class Enhance(QObject):
    changed = Signal(str)

    def __init__(self, qs: QSettings, parent=None):
        super().__init__(parent)
        self.qs = qs
        self._values: dict[str, object] = {}
        for key, default in DEFAULTS.items():
            v = qs.value(f"enhance/{key}", default, type=type(default))
            self._values[key] = v

    def __getitem__(self, key: str):
        return self._values[key]

    def set(self, key: str, value):
        if self._values[key] == value:
            return
        self._values[key] = value
        self.qs.setValue(f"enhance/{key}", value)
        if key in PICTURE:
            self._values["preset"] = self._matching_preset()
            self.qs.setValue("enhance/preset", self._values["preset"])
        self.changed.emit(key)

    def _matching_preset(self) -> str:
        now = {k: self._values[k] for k in PICTURE}
        for name, p in PRESETS.items():
            if all(now[k] == p.get(k, DEFAULTS[k]) for k in PICTURE):
                return name
        return "custom"

    def use_preset(self, name: str):
        for k in PICTURE:
            self._values[k] = PRESETS[name].get(k, DEFAULTS[k])
            self.qs.setValue(f"enhance/{k}", self._values[k])
        self._values["preset"] = name
        self.qs.setValue("enhance/preset", name)
        self.changed.emit("preset")

    def reset(self):
        for k, v in DEFAULTS.items():
            self._values[k] = v
            self.qs.remove(f"enhance/{k}")
        self.changed.emit("*")


# ------------------------------------------------------------------------------------------- sound
def audio_filter(e: Enhance, channels: int) -> str:
    """An FFmpeg filter chain for mpv's `af`, or "" for none."""
    if e["passthrough"]:
        return ""  # the sound goes to the receiver as it is
    f: list[str] = []
    if e["voices"] != "off":
        more = e["voices"] == "more"
        if channels in (6, 8):  # the voices have a channel of their own
            layout, boost = ("5.1" if channels == 6 else "7.1"), 2.4 if more else 1.6
            rest = 0.75 if more else 0.9
            f.append(f"aformat=channel_layouts={layout}")
            f.append(f"pan={layout}|" + "|".join(f"c{i}={boost if i == 2 else 1.0 if i == 3 else rest}*c{i}" for i in range(channels)))
        elif channels >= 2:  # take out what both sides share, which is mostly voices, and turn it up
            center, side = (0.95, 0.62) if more else (0.6, 0.85)
            f.append(f"aformat=channel_layouts=stereo,dialoguenhance=original=0.6:enhance={2.2 if more else 1.2}:voice=4")
            f.append(f"pan=stereo|c0={side}*c0+{center}*c2|c1={side}*c1+{center}*c2")
        f.append("highpass=f=70")
        f.append(f"equalizer=f=2700:t=q:w=0.8:g={4.5 if more else 2.5}")
    if e["night"] != "off":
        if e["night"] == "strong":
            f.append("acompressor=threshold=-36dB:ratio=7:attack=8:release=450:knee=6:makeup=12dB")
        else:
            f.append("acompressor=threshold=-28dB:ratio=3.2:attack=12:release=400:knee=6:makeup=6dB")
    if e["headphones"] and channels != 1:
        f.append("aformat=channel_layouts=stereo,crossfeed=strength=0.35:range=0.6")
    if f:
        f.append("alimiter=limit=0.94:attack=4:release=80:level=disabled")
    return ",".join(f)


# ------------------------------------------------------------------------------------------- picture
def _temperature(warmth: float) -> tuple[float, float, float]:
    """Gains for a warmer white; nothing gets brighter than it was."""
    k = max(0.0, min(1.0, warmth / 100))
    return 1.0, 1.0 - 0.20 * k, 1.0 - 0.52 * k


def shaders(e: Enhance, active: bool = True, a: access.Access | None = None) -> list[str]:
    """Small shaders with the current values written in. mpv keeps shaders by file name, so each text gets its own."""
    out = []
    if active and e["sharpen"]:
        out.append("//!HOOK SCALED\n//!BIND HOOKED\n//!DESC EG sharpen (contrast adaptive)\n" + f'''
vec4 hook() {{
    vec4 c = HOOKED_texOff(0);
    vec3 n = HOOKED_texOff(vec2(0, -1)).rgb, s = HOOKED_texOff(vec2(0, 1)).rgb;
    vec3 w = HOOKED_texOff(vec2(-1, 0)).rgb, o = HOOKED_texOff(vec2(1, 0)).rgb;
    vec3 lo = min(c.rgb, min(min(n, s), min(w, o))), hi = max(c.rgb, max(max(n, s), max(w, o)));
    vec3 amount = sqrt(clamp(min(lo, 1.0 - hi) / max(hi, vec3(1e-4)), 0.0, 1.0));
    vec3 k = amount * (-{0.06 + 0.14 * e["sharpen"] / 100:.4f});
    vec3 r = (c.rgb + k * (n + s + w + o)) / (1.0 + 4.0 * k);
    return vec4(clamp(r, lo - 0.04, hi + 0.04), c.a);
}}
''')
    if active and e["warmth"]:
        r, g, b = _temperature(e["warmth"])
        out.append("//!HOOK OUTPUT\n//!BIND HOOKED\n//!DESC EG warmth\n"
                   f"vec4 hook() {{ vec4 c = HOOKED_texOff(0); return vec4(c.rgb * vec3({r:.4f}, {g:.4f}, {b:.4f}), c.a); }}\n")
    if active and e["grain"]:
        out.append("//!HOOK OUTPUT\n//!BIND HOOKED\n//!DESC EG film grain\n" + f'''
float rnd(vec2 p) {{ return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }}
vec4 hook() {{
    vec4 c = HOOKED_texOff(0);
    vec2 p = floor(HOOKED_pos * HOOKED_size / {1.4:.1f});
    float n = rnd(p + random * 91.7) + rnd(p * 1.31 + random * 37.1) - 1.0;
    float l = dot(c.rgb, vec3(0.2126, 0.7152, 0.0722));
    return vec4(c.rgb + n * {0.10 * e["grain"] / 100:.4f} * (0.35 + 0.65 * (1.0 - abs(2.0 * l - 1.0))), c.a);
}}
''')
    if a is not None and (text := access.colour_shader(a)):
        out.append(text)  # last: it's about what reaches the eye
    files = []
    folder = paths.temp_dir() / "shaders"
    folder.mkdir(parents=True, exist_ok=True)
    for text in out:
        f = folder / f"{hashlib.sha1(text.encode()).hexdigest()[:16]}.glsl"
        if not f.exists():
            f.write_text(text, encoding="utf-8")
        files.append(str(f))
    return files


class Applier(QObject):
    """Brings the player in line with the settings."""

    motionGaveUp = Signal()

    def __init__(self, viewer, e: Enhance, a: access.Access, eq: Equalizer, parent=None):
        super().__init__(parent)
        self.v = viewer
        self.e = e
        self.a = a
        self.eq = eq
        self.eq_wanted = True          # not in the editor
        self.active = False
        self.crop = ""                 # black bars found in this video
        self._af: str | None = None
        self._af_shape = None          # the same without the equalizer's numbers
        self._eq_runs = False
        self._af_timer = QTimer(self, singleShot=True, interval=600, timeout=lambda: self._set_af(self._af or ""))
        self._shaders: list[str] | None = None
        self._motion = "off"
        self._hz = 0.0
        self._watch = QTimer(self, interval=1500, timeout=self._check_motion)
        self._last = (0, 0)
        self._strikes = 0

    # ---- what isn't tied to movie mode
    def apply_general(self):
        e, v = self.e, self.v
        v.set_prop("deinterlace", "auto" if e["deinterlace"] else "no")
        v.set_prop("audio-device", e["device"])
        v.set_prop("audio-spdif", "ac3,eac3,dts,dts-hd,truehd" if e["passthrough"] else "")
        self.apply_captions()
        v.set_flash_guard(self.a["flash"])

    def apply_captions(self):
        for name, value in access.caption_props(self.a.captions()).items():
            self.v.set_prop(name, value)

    def equalizer(self) -> tuple[int, int, int, int]:
        e = self.e
        return (e["brightness"], e["contrast"], e["saturation"], e["gamma"]) if self.active else (0, 0, 0, 0)

    def apply(self, active: bool, hz: float = 0.0):
        self.active = active
        self._hz = hz or self._hz
        e, v = self.e, self.v
        self.apply_sound()
        v.set_equalizer(*self.equalizer())
        on = active and e["deband"] in DEBAND
        v.set_prop("deband", "yes" if on else "no")
        if on:
            it, th, rg, gr = DEBAND[e["deband"]]
            for name, value in (("iterations", it), ("threshold", th), ("range", rg), ("grain", gr)):
                v.set_prop(f"deband-{name}", str(value))
        want = shaders(e, active, self.a)
        if want != self._shaders:
            self._shaders = want
            v.cmd("change-list", "glsl-shaders", "clr", "")
            for f in want:
                v.cmd("change-list", "glsl-shaders", "append", f)
        v.filled = active and e["fit"] == "fill"
        v.set_prop("panscan", "1.0" if v.filled else "0.0")
        v.set_prop("video-crop", self.crop if active and e["fit"] == "bars" else "")
        hdr = e["hdr"] if active else "auto"
        v.set_prop("tone-mapping", {"bright": "bt.2390", "detail": "hable"}.get(hdr, "auto"))
        v.set_prop("target-peak", "120" if hdr == "bright" else "auto")
        v.set_glow(e["glow"] / 100 if active else 0.0)
        self._apply_motion(e["motion"] if active else "off")

    def apply_sound(self):
        v = self.v
        params = v.prop("audio-params") or {}
        n, rate = int(params.get("channel-count") or 2), int(params.get("samplerate") or 48000)
        film = audio_filter(self.e, n) if self.active else ""
        own = [] if self.e["passthrough"] else access.audio_filter(self.a, n)
        eq = self.eq.on and self.eq_wanted and not self.e["passthrough"]
        parts = [f"lavfi=[{film}]"] if film else []
        if eq and self.eq.active:
            parts.append(f"@egeq:lavfi=[{self.eq.graph(rate)}]")
        if own:
            parts.append(f"lavfi=[{','.join(own)}]")
        af, shape = ",".join(parts), (film, eq, rate, tuple(own))
        if af == self._af:
            return
        self._af = af
        if eq and shape == self._af_shape and self._eq_runs:  # only a band moved: changed in place, so the sound doesn't stutter
            for command, value, target in self.eq.live():
                v.cmd("af-command", "egeq", command, value, target)
            self._af_timer.start()          # and for good, as a seek starts the filters anew
        else:
            self._af_shape = shape
            self._set_af(af)

    def _set_af(self, af: str):
        self._af_timer.stop()
        self._eq_runs = "@egeq" in af
        if not self.v.set_prop("af", af) and af:
            self.v.set_prop("af", "")

    # ---- smoother motion, with a watchdog
    def _apply_motion(self, mode: str):
        v = self.v
        if mode == self._motion:
            return
        self._motion = mode
        if mode == "off":
            self._watch.stop()
            v.set_prop("interpolation", "no")
            v.set_prop("video-sync", "audio")
            v.set_prop("display-fps-override", "0")
            return
        v.keep_reporting_swaps()
        v.set_prop("display-fps-override", f"{self._hz:.4f}")
        v.set_prop("tscale", "box")
        v.set_prop("tscale-window", "quadric")
        v.set_prop("tscale-radius", "1.1")
        v.set_prop("tscale-clamp", "0.0")
        v.set_prop("interpolation", "yes" if mode == "smooth" else "no")
        v.set_prop("video-sync", "display-resample")
        self._strikes = 0
        self._last = (-1, -1)
        self._watch.start()

    def _check_motion(self):
        v = self.v
        if v.paused or v.eof or not v.has_video:
            self._last = (-1, -1)
            return
        now = (int(v.prop("frame-drop-count", 0) or 0), int(v.prop("mistimed-frame-count", 0) or 0))
        if self._last[0] >= 0:
            lost = max(0, now[0] - self._last[0]) + max(0, now[1] - self._last[1])
            self._strikes = self._strikes + 1 if lost > 2 else max(0, self._strikes - 0.34)
            if self._strikes >= 3:
                self.e.set("motion", "off")
                self.motionGaveUp.emit()
                return
        self._last = now


# ------------------------------------------------------------------------------------------- black bars in the picture
def find_crop(path: str, duration: float, width: int, height: int) -> str:
    """"WxH+X+Y" of the picture without its built-in black bars, or "". Looks at several moments; the largest picture
    area counts, so a dark scene can't cut anything off."""
    if duration < 5 or not width:
        return ""
    found: list[tuple[int, int, int, int]] = []
    for k in range(6):
        t = duration * (0.12 + 0.14 * k)
        try:
            r = media._run([paths.ffmpeg_exe(), "-hide_banner", "-nostdin", *media.LOCAL_ONLY, "-ss", f"{t:.2f}", "-i", path, "-map", "0:V:0",
                            "-frames:v", "8", "-vf", "cropdetect=limit=24:round=2:reset=0", "-f", "null", "-"], timeout=20, low=True)
        except (OSError, subprocess.TimeoutExpired):
            continue
        hits = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", r.stderr or "")
        if hits:
            found.append(tuple(map(int, hits[-1])))
    found = [f for f in found if f[0] > width * 0.4 and f[1] > height * 0.4]
    if len(found) < 3:
        return ""
    left, top = min(f[2] for f in found), min(f[3] for f in found)
    right, bottom = max(f[2] + f[0] for f in found), max(f[3] + f[1] for f in found)
    w, h = right - left, bottom - top
    if w >= width * 0.985 and h >= height * 0.985:
        return ""
    if Counter(found).most_common(1)[0][1] < 2 and (w < width * 0.6 or h < height * 0.6):
        return ""  # too unsure for such a large cut
    return f"{w}x{h}+{left}+{top}"


class CropFinder(QObject):
    found = Signal(str, str)  # path, crop

    def __init__(self, parent=None):
        super().__init__(parent)
        self._known: dict[str, str] = {}
        self._busy: set[str] = set()
        self.found.connect(lambda p, c: (self._known.__setitem__(p, c), self._busy.discard(p)))

    def known(self, path: str) -> str | None:
        return self._known.get(path)

    def look(self, path: str, duration: float, width: int, height: int):
        if path in self._known or path in self._busy:
            return
        self._busy.add(path)

        def work():
            try:
                crop = find_crop(path, duration, width, height)
                self.found.emit(path, crop)
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True).start()
