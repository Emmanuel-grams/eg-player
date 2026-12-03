"""The enhancements: what there is, what each is made of (processors of shell/egfx.h), and which are on."""
from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Signal

(EQ_, DYN_, SUB_, PBASS_, EXC_, SHAPE_, CRUSH_, COMP_, MB_, GATE_, LIMIT_, TRANS_, AGC_, WIDE_, HAAS_, PSEUDO_, SPK_, ORBIT_, CENTER_, XTC_, VERB_, SPRING_, REVERSE_,
 DELAY_, TAPS_, CHORUS_, PHASER_, TREM_, ROTARY_, SHIFT_, FILTER_, RESON_, NOISE_, WOW_, CLICK_, HUM_, DENOISE_, PITCH_, SPECTRAL_, CONV_, ALIGN_, HARM_, STUTTER_, CLOUD_,
 PCOMP_, PLIMIT_, LPEQ_) = range(47)
PK, LS, HS, LP, HP, BP, NOTCH, ALLPASS = 0, 1, 2, 3, 4, 6, 7, 8
MOST = 24        # at once
WHERE, DELTA = 56, 57   # settings every processor has (egfx.h): where it works, and how much of only what it changes is heard
EQN, LPB = 13, 10       # sections in one equalizer, bands in the linear phase one

CATEGORIES = ("Bass", "Treble", "Tone", "Voice", "Stems", "Clarity", "Warmth", "Punch", "Loudness", "Stereo", "Headphones", "Loudspeakers", "Rooms", "Echo", "Movement", "Old machines", "Repair", "Pitch", "Strange", "Surroundings")


# ---------------------------------------------------------------------- the processors, with their settings in words
def EQ(*bands, mode=0, gain=0.0):
    p = [mode, gain]
    for b in bands[:9]:
        p += list(b)
    while len(p) < 38:
        p += [-1, 1000, 0, 1]
    return EQ_, p


def DYN(f, thr, rng, q=1.0, kind=PK, strength=.6, att=4, rel=90):
    return DYN_, [f, q, kind, thr, strength, rng, att, rel]


def SUB(f=90, amount=.5, drive=0.0):
    return SUB_, [f, amount, drive]


def PBASS(f=100, amount=.5, keep=1.0, even=.6):
    return PBASS_, [f, amount, keep, even]


def EXC(f=3500, drive=3, amount=.4, even=.4):
    return EXC_, [f, drive, amount, even]


def SHAPE(kind, drive=6, bias=0.0, lp=0, mix=1.0, out=None, hp=0):
    return SHAPE_, [kind, drive, bias, lp, mix, -drive * .75 if out is None else out, hp]


def CRUSH(bits=8, rate=11025, mix=1.0, mu=0.0):
    return CRUSH_, [bits, rate, mix, mu]


def COMP(thr=-20, ratio=3, knee=6, att=10, rel=120, gain=0, mix=1.0, look=0, rms=0, blind=0, up=0):
    return COMP_, [thr, ratio, knee, att, rel, gain, mix, look, rms, blind, up]


def MB(thr=(-24, -24, -24, -24), ratio=2.5, att=12, rel=140, gain=(0, 0, 0, 0), f=(120, 800, 5000), up=0, mix=1.0):
    return MB_, [*f, *thr, ratio, att, rel, *gain, up, mix]


def GATE(thr=-50, ratio=3, att=2, hold=40, rel=150, rng=40):
    return GATE_, [thr, ratio, att, hold, rel, -abs(rng)]


def LIMIT(drive=6, ceil=-1, rel=80, soft=0.0):
    return LIMIT_, [drive, ceil, rel, soft]


def TRANS(attack=0, sustain=0, lo=0, hi=0):
    return TRANS_, [attack, sustain, lo, hi]


def AGC(target=-18, sec=2.5, up=12, down=12):
    return AGC_, [target, sec, up, down]


def WIDE(low=1.0, mid=1.0, high=1.0, f1=200, f2=3000, m=0, s=0, turn=0):
    return WIDE_, [low, mid, high, f1, f2, m, s, turn]


def HAAS(ms=12, amount=.4, lo=200, hi=9000, other=0):
    return HAAS_, [ms, amount, lo, hi, other]


def PSEUDO(amount=.6, spread=.5, lo=180):
    return PSEUDO_, [amount, spread, lo]


def SPK(angle=30, mix=.8, room=.0, size=1.0, bright=0.0, head=1.0):
    return SPK_, [angle, mix, room, size, bright, head]


def ORBIT(hz=.1, depth=1.0, way=0, back=.6, bass=90):
    return ORBIT_, [hz, depth, way, back, bass]


def CENTER(mid=-60, rest=0, lo=120, hi=9000, sharp=1.6):
    return CENTER_, [mid, rest, lo, hi, sharp]


def XTC(us=90, att=3.0, lo=250, hi=5000):
    return XTC_, [us, att, lo, hi]


def VERB(size=1.0, sec=1.5, damp=6000, pre=10, wet=.25, dry=1.0, early=.2, mod=.15, lo=120, hi=14000, width=1.0, diff=1.0, shimmer=0.0, cut=0, duck=0.0):
    return VERB_, [size, sec, damp, pre, mod, lo, width, wet, dry, early, diff, shimmer, cut, hi, duck]


def SPRING(sec=1.6, tension=42, wet=.4, tone=4200):
    return SPRING_, [sec, tension, wet, tone]


def REVERSE(ms=420, wet=.6, again=.0):
    return REVERSE_, [ms, wet, again]


def DELAY(left=350, right=350, again=.35, across=0.0, lo=120, hi=7000, wet=.35, wow=0.0, warm=0.0, duck=0.0, dry=1.0):
    return DELAY_, [left, right, again, across, lo, hi, wet, wow, warm, duck, dry]


def TAPS(n=6, ms=70, fall=.7, spread=1.0, hi=7000, wet=.4):
    return TAPS_, [n, ms, fall, spread, hi, wet]


def CHORUS(voices=3, hz=.6, depth=3.0, ms=12, again=0.0, width=1.0, wet=.5, dry=1.0, bass=120):
    return CHORUS_, [voices, hz, depth, ms, again, width, wet, dry, bass]


def PHASER(stages=6, hz=.3, octaves=1.2, mid=900, again=.4, stereo=.5, wet=1.0):
    return PHASER_, [stages, hz, octaves, mid, again, stereo, wet]


def TREM(hz=4, depth=.6, shape=0, apart=0.0, split=0, smooth=2):
    return TREM_, [hz, depth, shape, apart, split, smooth]


def ROTARY(speed=0.0, depth=.8, horn=.1, drive=.2, mix=1.0):
    return ROTARY_, [speed, depth, horn, drive, mix]


def SHIFT(hz=30, kind=1, wet=1.0, slow=0.0, by=0.0):
    return SHIFT_, [hz, kind, wet, slow, by]


def FILTER(kind=0, f=1000, q=.8, hz=0.0, octaves=0.0, env=0.0, att=8, rel=160, mix=1.0, steep=0):
    return FILTER_, [kind, f, q, hz, octaves, env, att, rel, mix, steep]


def RESON(f=110, chord=1, long=.94, tone=4000, wet=.4):
    return RESON_, [f, chord, long, tone, wet]


def NOISE(kind, db=-38, tone=14000, follow=0.0, width=1.0):
    return NOISE_, [kind, db, tone, follow, width]


def WOW(wow=1.0, wow_hz=.6, flutter=.08, flutter_hz=7.0, rnd=.3, once=0.0):
    return WOW_, [wow, wow_hz, flutter, flutter_hz, rnd, once]


def CLICK(eager=.5, ms=.6):
    return CLICK_, [eager, ms]


def HUM(hz=50, n=6, q=18, mix=1.0):
    return HUM_, [hz, n, q, mix]


def DENOISE(db=12, thr=3, lo=0, smooth=.6):
    return DENOISE_, [db, thr, lo, smooth]


def PITCH(left=0.0, right=0.0, ms=60, wet=1.0, dry=0.0, late=0):
    return PITCH_, [left, right, ms, wet, dry, late]


def SPECTRAL(kind, amount=.6, mix=1.0):
    return SPECTRAL_, [kind, amount, mix]


def CONV(wet=.5, dry=1.0, late=0):
    return CONV_, [wet, dry, late]


def ALIGN(left=0.0, right=0.0, gl=0.0, gr=0.0, il=0, ir=0, swap=0):
    return ALIGN_, [left, right, gl, gr, il, ir, swap]


def HARM(h2=0.0, h3=0.0, h4=0.0, h5=0.0, lo=80, hi=6000):
    return HARM_, [h2, h3, h4, h5, lo, hi]


def STUTTER(ms=120, again=3, likely=.3, mix=1.0):
    return STUTTER_, [ms, again, likely, mix]


def CLOUD(ms=180, many=14, back=1.0, semis=0.0, wet=.5):
    return CLOUD_, [ms, many, back, semis, wet]


# ---------------------------------------------------------------------- what there is
@dataclass(frozen=True)
class Slider:
    name: str
    low: float
    high: float
    default: float
    unit: str = "%"
    choices: tuple = ()          # names for 0, 1, 2...
    off: str = ""                # at its end (`off_high`: the high one) it's this, and the processor gets 0
    off_high: bool = False
    logs: bool = False           # a log scale, whatever the unit

    def is_off(self, v: float) -> bool:
        return bool(self.off) and (v >= self.high if self.off_high else v <= self.low)

    def raw(self, v: float) -> float:
        """What the processor gets"""
        return 0.0 if self.is_off(v) else v / 100 if self.unit == "%" else v

    def text(self, v: float) -> str:
        if self.choices:
            return self.choices[max(0, min(len(self.choices) - 1, int(round(v))))]
        if self.is_off(v):
            return self.off
        if self.unit == "Q":
            return f"Q {v:.2f}"
        if self.unit == ":1":
            return f"{v:.2f}:1" if v < 10 else f"{v:.0f}:1"
        if self.unit == "±":
            return f"{v:+.2f}"
        if self.unit == "n":
            return f"{v:.1f}"
        if self.unit == "%":
            return f"{v:.0f} %"
        if self.unit == "dB":
            return f"{v:+.1f} dB"
        if self.unit == "Hz":
            return f"{v / 1000:.2f} kHz" if v >= 1000 else f"{v:.0f} Hz" if v >= 20 else f"{v:.2f} Hz"
        if self.unit == "x":
            return f"{v:.2f}x"
        if self.unit == "":
            return f"{v:g}"
        return f"{v:.2f} {self.unit}" if abs(v) < 10 and self.unit not in ("ms", "°") else f"{v:.0f} {self.unit}"

    @property
    def log(self) -> bool:
        return self.low > 0 and (self.logs or (self.unit in ("Hz", "ms") and self.high / self.low > 8))

    @property
    def whole(self) -> bool:
        """only whole numbers"""
        return self.unit == "" or bool(self.choices)


@dataclass(frozen=True)
class Enhancement:
    key: str
    name: str
    category: str
    text: str
    sliders: tuple
    make: object
    level: bool = False          # it's meant to change how loud it is
    file: bool = False           # it needs a recording to work with
    pro: bool = False            # a processor for the engineer's view: with its real settings, there as often as wanted
    view: str = ""               # what the engineer's view draws for it: eq, comp, limit, gate, multiband, dyn

    def rack(self, values: list[float]) -> list[tuple[int, list[float]]]:
        v = [max(s.low, min(s.high, x)) for s, x in zip(self.sliders, values)]
        return self.make(*[s.raw(x) for s, x in zip(self.sliders, v)])

    def defaults(self) -> list[float]:
        return [s.default for s in self.sliders]


ALL: list[Enhancement] = []
_cat = ""


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def A(d=50, name="Amount"):
    return Slider(name, 0, 100, d)


def dB(name, lo, hi, d):
    return Slider(name, lo, hi, d, "dB")


def Hz(name, lo, hi, d):
    return Slider(name, lo, hi, d, "Hz")


def ms(name, lo, hi, d):
    return Slider(name, lo, hi, d, "ms")


def sec(name, lo, hi, d):
    return Slider(name, lo, hi, d, "s")


def add(name, text, sliders, make, level=False, file=False):
    ALL.append(Enhancement(slug(name), name, _cat, text, tuple(sliders), make, level, file))


def simple(name, text, fn, d=50):
    """With one slider, the amount."""
    add(name, text, [A(d)], fn)


# ---- Bass
_cat = "Bass"
add("Bass boost", "More of everything that's low, evenly.", [dB("Boost", 0, 15, 6), Hz("Below", 40, 300, 110)], lambda g, f: [EQ((LS, f, g, .7))])
add("Deep bass", "Only the lowest octave.", [dB("Boost", 0, 15, 6)], lambda g: [EQ((LS, 55, g, .75))])
add("Bass punch", "Where a kick drum hits.", [dB("Boost", 0, 12, 4), Hz("At", 50, 150, 85)], lambda g, f: [EQ((PK, f, g, 1.2)), TRANS(g * .7, 0, 30, 180)])
add("Warm bass", "Around 120 Hz, where bass guitars sing.", [dB("Boost", 0, 12, 4)], lambda g: [EQ((PK, 125, g, .8), (PK, 300, -g * .25, 1))])
simple("Sub octave", "Adds a tone one octave below the bass.", lambda a: [SUB(90, a * 1.1, .3)])
simple("Deeper sub octave", "The same from a lower edge, for large loudspeakers.", lambda a: [SUB(60, a * 1.4, .2)])
simple("Bass for small speakers", "Adds overtones, from which the ear hears bass a small loudspeaker can't play.", lambda a: [PBASS(110, a * 1.2, 1, .6)])
simple("Bass for phones", "The same, with the bass itself taken away, so nothing rattles.", lambda a: [PBASS(170, a * 1.5, 1 - a, .5)])
add("Tight bass", "Shorter, drier low notes.", [A()], lambda a: [TRANS(2 * a, -14 * a, 25, 160)])
add("Long bass", "Low notes ring longer.", [A()], lambda a: [TRANS(0, 12 * a, 25, 140)])
simple("Steady bass", "Keeps the level of the bass even.", lambda a: [MB((-30 * a - 6, 0, 0, 0), 4, 15, 160, (6 * a, 0, 0, 0))])
simple("Moving bass", "Lifts the bass only when it's quiet.", lambda a: [DYN(80, -30, 10 * a, .8, LS, .7, 15, 250)])
simple("Bass in the middle", "Makes everything below 150 Hz mono, as on a record.", lambda a: [WIDE(1 - a, 1, 1, 150, 3000)], 100)
add("Bass cleaner", "Takes away mud between bass and voices.", [dB("Cut", 0, 12, 4)], lambda g: [EQ((PK, 260, -g, .9)), DYN(220, -24, -g * .7, 1.1)])
simple("Growling bass", "Drives the bass into gentle distortion.", lambda a: [HARM(.25 * a, .30 * a, .12 * a, .06 * a, 25, 220)])
add("Rumble filter", "Takes away what's too low to hear, but costs power.", [Hz("Below", 10, 80, 28)], lambda f: [EQ((HP, f, 0, .54), (HP, f, 0, 1.3))])
add("Bass shelf and dip", "A boost with a dip above it, as in old studio equalizers.", [dB("Boost", 0, 12, 6)], lambda g: [EQ((LS, 65, g, .9), (PK, 210, -g * .4, .9))])
simple("Club bass", "Sub octave, punch and a firm grip.", lambda a: [EQ((LS, 60, 7 * a, .8)), SUB(75, .5 * a, .4), COMP(-16, 3, 6, 12, 110, 2 * a, .6 * a, 0, 0)])

# ---- Treble
_cat = "Treble"
add("Treble boost", "More of everything that's high.", [dB("Boost", 0, 12, 4), Hz("Above", 2000, 12000, 6000)], lambda g, f: [EQ((HS, f, g, .7))])
add("Treble cut", "Softer highs.", [dB("Cut", 0, 15, 4), Hz("Above", 2000, 12000, 6000)], lambda g, f: [EQ((HS, f, -g, .7))])
add("Air", "A breath above 12 kHz.", [dB("Boost", 0, 10, 4)], lambda g: [EQ((HS, 13000, g, .6))])
add("Sparkle", "Cymbals and strings shine.", [dB("Boost", 0, 10, 3)], lambda g: [EQ((PK, 8500, g, .8), (HS, 14000, g * .4, .7))])
add("Presence", "Nearer, around 4 kHz.", [dB("Boost", 0, 8, 3)], lambda g: [EQ((PK, 4200, g, .8))])
simple("Exciter", "New overtones for dull recordings.", lambda a: [EXC(3500, 4, .6 * a, .4)])
simple("Silk exciter", "Only the finest ones, above 8 kHz.", lambda a: [EXC(8000, 5, .8 * a, .7)])
simple("Crisp", "Overtones that bite a little.", lambda a: [EXC(2400, 6, .5 * a, .1)])
simple("Bring back highs", "Rebuilds what small MP3 files have lost.", lambda a: [EXC(7000, 6, .9 * a, .3), EQ((HS, 11000, 5 * a, .7))])
add("Soften harshness", "Turns sharp places down only while they're sharp.", [A()], lambda a: [DYN(3200, -32, -9 * a, 1.0, PK, .8), DYN(6500, -36, -7 * a, 1.0, PK, .8)])
add("Softer S", "Takes the hiss out of sung S sounds.", [A(), Hz("At", 4000, 10000, 6800)], lambda a, f: [DYN(f, -38, -14 * a, 1.4, PK, .9, 1, 60)])
simple("Softer cymbals", "Only when they're loud.", lambda a: [DYN(9500, -40, -10 * a, .8, HS, .8, 2, 90)])
simple("Moving treble", "Lifts the highs only when they're quiet.", lambda a: [DYN(7000, -42, 9 * a, .8, HS, .6, 10, 200)])
add("Hiss filter", "Nothing above this.", [Hz("Above", 4000, 18000, 12000)], lambda f: [EQ((LP, f, 0, .54), (LP, f, 0, 1.3))])
simple("Glass", "Bright and hard, for a moment of surprise.", lambda a: [EQ((PK, 5200, 6 * a, 1.2), (HS, 9000, 6 * a, .7), (LS, 200, -4 * a, .7))])

# ---- Tone
_cat = "Tone"
add("Tilt", "Darker to the left, brighter to the right.", [dB("Tilt", -8, 8, 2)], lambda g: [EQ((LS, 700, -g, .4), (HS, 1100, g, .4))])
simple("Smile", "More bass and treble, less in between.", lambda a: [EQ((LS, 90, 8 * a, .7), (PK, 900, -4 * a, .6), (HS, 9000, 7 * a, .7))])
simple("Frown", "More middle, less at both ends.", lambda a: [EQ((LS, 100, -7 * a, .7), (PK, 1200, 5 * a, .6), (HS, 8000, -7 * a, .7))])
simple("Warm", "A little more below, a little less above.", lambda a: [EQ((LS, 200, 5 * a, .6), (HS, 5000, -4 * a, .6))])
simple("Bright", "The other way round.", lambda a: [EQ((LS, 200, -3 * a, .6), (HS, 4000, 5 * a, .6))])
simple("Dark", "As if from the next room, only nicer.", lambda a: [EQ((HS, 3000, -9 * a, .6), (LS, 120, 3 * a, .7))])
simple("Neutral studio", "Evens out what most pop mixes have too much of.", lambda a: [EQ((LS, 70, -2 * a, .7), (PK, 250, -3 * a, .9), (PK, 3000, -2 * a, 1), (PK, 7500, -2 * a, 1.2))])
simple("Vinyl balance", "Round lows, soft highs.", lambda a: [EQ((LS, 100, 3 * a, .7), (PK, 2500, -1.5 * a, .8), (HS, 10000, -5 * a, .7))])
simple("Tube radio balance", "Full middle, short at both ends.", lambda a: [EQ((HP, 60 + 90 * a, 0, .7), (PK, 700, 4 * a, .7), (LP, 16000 - 9000 * a, 0, .7))])
simple("Acoustic", "Wood and strings.", lambda a: [EQ((PK, 120, 3 * a, .9), (PK, 400, -2 * a, 1), (PK, 2500, 2.5 * a, .9), (HS, 9000, 4 * a, .7))])
simple("Classical", "Quiet bass, open highs.", lambda a: [EQ((LS, 60, 2 * a, .7), (PK, 450, -2 * a, .8), (HS, 8000, 4 * a, .7))])
simple("Jazz", "Round and near.", lambda a: [EQ((LS, 90, 4 * a, .7), (PK, 350, -2 * a, 1), (PK, 1800, 2 * a, .8), (HS, 10000, 3 * a, .7))])
simple("Rock", "Guitars in front.", lambda a: [EQ((LS, 80, 5 * a, .7), (PK, 500, -3 * a, .9), (PK, 2800, 4 * a, .9), (HS, 8000, 4 * a, .7))])
simple("Metal", "Scooped and sharp.", lambda a: [EQ((LS, 85, 6 * a, .8), (PK, 550, -6 * a, .8), (PK, 4000, 5 * a, 1), (HS, 9000, 4 * a, .7))])
simple("Electronic", "Sub and shine.", lambda a: [EQ((LS, 55, 7 * a, .8), (PK, 300, -3 * a, .9), (HS, 10000, 6 * a, .7))])
simple("Hip-hop", "Weight below, voices clear.", lambda a: [EQ((LS, 65, 8 * a, .8), (PK, 280, -3 * a, .9), (PK, 3200, 3 * a, .9), (HS, 11000, 2 * a, .7))])
simple("Pop", "Voices forward, everything tidy.", lambda a: [EQ((LS, 80, 3 * a, .7), (PK, 250, -2.5 * a, 1), (PK, 2200, 3 * a, .8), (HS, 10000, 3.5 * a, .7))])
simple("Piano", "Clear hammers, full body.", lambda a: [EQ((PK, 90, 2.5 * a, .9), (PK, 330, -2 * a, 1), (PK, 2700, 3 * a, .8), (HS, 9000, 2 * a, .7))])
simple("Small hours", "Everything softer except the voice.", lambda a: [EQ((LS, 120, -5 * a, .7), (PK, 1600, 2 * a, .7), (HS, 5000, -6 * a, .7))])
add("Middle up or down", "Everything around one place.", [dB("By", -10, 10, 3), Hz("At", 200, 6000, 1000)], lambda g, f: [EQ((PK, f, g, .7))])
add("One frequency out", "A narrow cut for something that rings.", [Hz("At", 40, 14000, 1000), dB("Cut", 0, 30, 18)], lambda f, g: [EQ((PK, f, -g, 14))])

# ---- Voice
_cat = "Voice"
simple("Clear voice", "Less below, more where words are.", lambda a: [EQ((LS, 180, -5 * a, .7), (PK, 380, -3 * a, 1), (PK, 2600, 5 * a, .8), (PK, 5200, 2 * a, 1))])
simple("Voice forward", "Lifts what's in the middle, where singers are.", lambda a: [CENTER(6 * a, -2 * a, 140, 8000, 1.4)])
simple("Voice back", "Puts singers further behind.", lambda a: [CENTER(-10 * a, 1.5 * a, 140, 9000, 1.6)])
simple("Karaoke", "Takes away what's in the middle: in most songs the voice. The bass stays.", lambda a: [CENTER(-60 * a, 0, 130, 12000, 1.2)], 100)
simple("Karaoke, the old way", "Left minus right; mono, but nothing is recalculated.", lambda a: [EQ((LS, 120, 0, .7)), WIDE(1, 1, 1, 140, 3000, -60 * a, 3 * a)], 100)
simple("Only the middle", "The opposite: what's on both sides equally.", lambda a: [CENTER(0, -60 * a, 100, 14000, 1.2)], 100)
simple("Warm voice", "More chest, fewer edges.", lambda a: [EQ((PK, 220, 4 * a, .9), (PK, 3500, -2.5 * a, .9)), HARM(.12 * a, .03 * a, 0, 0, 150, 2500)])
simple("Radio voice", "Close, even and full.", lambda a: [COMP(-28, 4, 6, 5, 90, 6 * a, a, 0, 1, 100), EQ((PK, 140, 4 * a, .9), (PK, 4500, 4 * a, .9))])
simple("Podcast", "Speech at one level, without rumble.", lambda a: [EQ((HP, 85, 0, .7)), AGC(-20, 1.6, 12 * a, 10 * a), COMP(-24, 3, 8, 8, 140, 3 * a, a), DYN(6500, -38, -8 * a, 1.2)])
simple("Audiobook", "Soft, even, easy to listen to for hours.", lambda a: [EQ((HP, 90, 0, .7), (PK, 2500, 2 * a, .8), (HS, 8000, -4 * a, .7)), COMP(-30, 2.5, 10, 15, 250, 4 * a, a, 0, 1)])
simple("Old lecture", "For speech recorded far away: closer and drier.", lambda a: [EQ((HP, 140, 0, .7), (PK, 2800, 6 * a, .8)), TRANS(0, -12 * a, 200, 0), AGC(-19, 2, 15 * a, 8)])
simple("Softer breath", "Breaths between words step back.", lambda a: [GATE(-42, 1.8, 3, 60, 180, 14 * a)])
simple("Choir around", "Doubles voices slightly out of tune.", lambda a: [CHORUS(5, .55, 2.2, 14, 0, 1, .55 * a, 1, 250)])
add("Sung in unison", "A second voice beside the first.", [A(), ms("Late", 5, 60, 22)], lambda a, t: [PITCH(.09, -.09, 50, .6 * a, 1, t)])

# ---- Stems: the song split into its parts (stems.py), each as loud as set. Nothing for the rack: the song plays from them.
_cat = "Stems"
STEM_KEYS: dict[str, tuple[tuple[int, ...], ...]] = {}   # an enhancement of stems: the parts each slider sets
STEM_NAMES = ("Drums", "Bass", "The rest", "Vocals")    # the parts, in the order the file has them


def _part(name, d=0.0):
    return Slider(name, -30, 12, d, "dB", off="Gone")


def _stems(name, text, sliders, parts):
    add(name, text, sliders, lambda *a: [])
    STEM_KEYS[slug(name)] = parts


STEMS = "stems"
_stems("Stems", "Splits each song into vocals, drums, bass and the rest, on this PC, and plays each as loud as set here. A song "
       "is split the first time it plays with this on (a 4-minute song takes about a minute); until then it plays as it is. "
       "More: Settings → Music.", [_part("Vocals"), _part("Drums"), _part("Bass"), _part("The rest")],
       ((3,), (0,), (1,), (2,)))
_stems("No vocals", "The song without its singers, split from it: unlike Karaoke, not only what's in the middle goes.",
       [_part("Vocals", -30)], ((3,),))
_stems("Vocals alone", "Only the singers, split from the song.", [_part("The rest", -30)], ((0, 1, 2),))
_stems("No drums", "The song without its drums, to play them along.", [_part("Drums", -30)], ((0,),))
_stems("No bass", "The song without its bass, to play it along.", [_part("Bass", -30)], ((1,),))

# ---- Clarity
_cat = "Clarity"
simple("Clarity", "Less mud, more detail.", lambda a: [EQ((PK, 280, -4 * a, .8), (PK, 3200, 2.5 * a, .8), (HS, 9000, 3 * a, .7))])
simple("Detail", "Quiet things come up, loud ones stay.", lambda a: [COMP(-34, 2.2, 10, 15, 180, 0, a, 0, 1, 80, 8 * a)])
simple("Fine detail", "The same, only in the highs.", lambda a: [MB((0, 0, -40, -44), 2, 8, 120, (0, 0, 0, 0), (200, 1500, 5000), 8 * a)])
simple("Separation", "Voices and instruments stand apart.", lambda a: [SPECTRAL(3, .55 * a, 1)])
simple("De-mud", "Takes away thickness only where it gathers.", lambda a: [DYN(260, -28, -9 * a, .9, PK, .8, 20, 200), DYN(420, -30, -6 * a, 1.1, PK, .8, 20, 200)])
simple("De-box", "Takes away the sound of a small box.", lambda a: [DYN(550, -30, -8 * a, 1.1, PK, .8, 15, 180)])
simple("Definition", "Sharper beginnings of notes.", lambda a: [TRANS(8 * a, 0, 1500, 0)])
simple("Focus", "Middle clearer, sides calmer.", lambda a: [EQ((PK, 2800, 3 * a, .8), mode=1), EQ((PK, 500, -2 * a, .8), (HS, 7000, -1.5 * a, .7), mode=2)])
simple("Dry", "Less of the room it was recorded in.", lambda a: [TRANS(1 * a, -13 * a, 250, 0)])
simple("Open window", "Lifts a veil: presence, air and width.", lambda a: [EQ((PK, 4000, 2 * a, .8), (HS, 12000, 4 * a, .6)), WIDE(1, 1 + .15 * a, 1 + .4 * a)])
simple("Micro-contrast", "Small differences in level get larger.", lambda a: [MB((-38, -38, -38, -38), .75, 8, 90, (0, 0, 0, 0), mix=.7 * a)])
simple("Resonance tamer", "Turns down whatever sticks out, all over.", lambda a: [DYN(180, -26, -6 * a, 2), DYN(700, -28, -6 * a, 2), DYN(1500, -30, -6 * a, 2), DYN(3000, -32, -6 * a, 2), DYN(5500, -34, -6 * a, 2)])
simple("Hidden layer", "Brings out what's between the loud lines.", lambda a: [SPECTRAL(3, -.5 * a, .7), COMP(-36, 2, 10, 10, 200, 0, a, 0, 1, 0, 6 * a)])

# ---- Warmth
_cat = "Warmth"
simple("Tube", "The soft bend of a single valve.", lambda a: [SHAPE(1, 3 + 9 * a, .12, 18000, .35 + .5 * a)], 40)
simple("Tube, push-pull", "Two valves against each other: odd overtones only.", lambda a: [SHAPE(0, 3 + 9 * a, 0, 18000, .3 + .5 * a)], 40)
simple("Triode", "Mostly the second overtone.", lambda a: [HARM(.16 * a, .02 * a, .01 * a, 0, 60, 8000)])
simple("Pentode", "Mostly the third.", lambda a: [HARM(.04 * a, .14 * a, .02 * a, .05 * a, 60, 8000)])
simple("Tape", "Rounds peaks, thickens the middle.", lambda a: [SHAPE(2, 2 + 10 * a, .02, 16500, .5 + .5 * a), EQ((PK, 75, 2.5 * a, .9), (HS, 12000, -3 * a, .7))], 40)
simple("Tape, pushed hard", "As if the needle stood in the red.", lambda a: [EQ((HS, 3000, 4 * a, .6)), SHAPE(2, 8 + 12 * a, .03, 14000, 1), EQ((HS, 3000, -5 * a, .6), (PK, 80, 3 * a, .9))], 40)
simple("Cassette warmth", "Narrow, soft and round.", lambda a: [SHAPE(2, 6 * a + 2, .03, 12000, .8), EQ((HP, 45, 0, .7), (PK, 110, 2 * a, .9), (HS, 8000, -5 * a, .7))], 40)
simple("Transformer", "Iron: bends the bass first.", lambda a: [HARM(.05 * a, .22 * a, 0, .05 * a, 20, 180), EQ((PK, 60, 1.5 * a, .9), (HS, 15000, -1.5 * a, .7))])
simple("Console", "A hint of every channel it went through.", lambda a: [SHAPE(7, 1 + 5 * a, .04, 0, .5), EQ((PK, 100, 1.2 * a, .8), (HS, 11000, 1.2 * a, .6))])
simple("Analogue sum", "Glues a digital mix.", lambda a: [SHAPE(10, 4 * a, .03, 0, .4), COMP(-18, 1.6, 10, 25, 200, 1 * a, a, 0, 1)])
simple("Soft clip", "Rounds off only the highest peaks.", lambda a: [SHAPE(7, 6 * a, 0, 0, 1)])
simple("Warm middle", "Overtones where voices and guitars are.", lambda a: [HARM(.12 * a, .06 * a, 0, 0, 200, 1800), EQ((PK, 350, 1.5 * a, .8))])
simple("Velvet", "Smooth highs, a little body.", lambda a: [HARM(.08 * a, 0, 0, 0, 100, 1500), EQ((HS, 6500, -3 * a, .6), (PK, 180, 2 * a, .8))])
simple("Glow", "Second overtone and a trace of hall.", lambda a: [HARM(.1 * a, .02 * a, 0, 0, 120, 5000), VERB(.5, .7, 5000, 5, .10 * a, 1, .1)])
simple("Overdrive", "A small amplifier turned up.", lambda a: [SHAPE(0, 10 + 18 * a, .1, 9000, .4 + .6 * a, None, 80)], 40)
simple("Distortion", "Turned up all the way.", lambda a: [SHAPE(3, 16 + 22 * a, .05, 7500, .4 + .6 * a, None, 100)], 40)
simple("Fuzz", "Torn cardboard, as in the sixties.", lambda a: [SHAPE(6, 14 + 20 * a, .1, 6500, .4 + .6 * a, None, 90)], 40)
simple("Rectifier", "Folds the wave over: an octave higher, rough.", lambda a: [SHAPE(5, 6 + 8 * a, 0, 8000, a, -6)], 40)
simple("Wave folder", "Folds it many times: bells and metal.", lambda a: [SHAPE(4, 4 + 14 * a, 0, 9000, .3 + .6 * a)], 40)
simple("Worn amplifier", "Quiet parts crackle a little.", lambda a: [SHAPE(8, 4, 0, 9000, .7 * a, 0)], 40)

# ---- Punch
_cat = "Punch"
simple("Punch", "Harder beginnings everywhere.", lambda a: [TRANS(9 * a, -1 * a)])
simple("Snap", "Only snares and claps.", lambda a: [TRANS(10 * a, 0, 900, 7000)])
simple("Kick", "Only the bass drum.", lambda a: [TRANS(11 * a, 0, 30, 130)])
simple("Softer hits", "Beginnings step back.", lambda a: [TRANS(-9 * a, 2 * a)])
simple("Sustain", "Notes last longer.", lambda a: [TRANS(0, 10 * a)])
simple("Glue", "A slow compressor that holds the mix together.", lambda a: [COMP(-20, 2, 10, 30, 180, 2 * a, a, 0, 1, 60)])
simple("Pump", "Breathes with the kick.", lambda a: [COMP(-26, 5, 4, 2, 220, 5 * a, a, 0, 0)])
simple("Parallel punch", "A crushed copy under the real one.", lambda a: [COMP(-36, 10, 2, 1, 80, 14 * a, .45 * a, 0, 0)])
simple("New York drums", "The same with bass and treble lifted.", lambda a: [COMP(-34, 8, 2, 3, 90, 10 * a, .4 * a), EQ((LS, 90, 3 * a, .7), (HS, 9000, 3 * a, .7))])
simple("Optical compressor", "Slow, kind, for voices.", lambda a: [COMP(-24, 3, 14, 18, 420, 4 * a, a, 0, 1)])
simple("Fast compressor", "As quick as a transistor.", lambda a: [COMP(-22, 6, 2, .4, 60, 5 * a, a)])
simple("Multiband compressor", "Four bands, each for itself.", lambda a: [MB((-26, -26, -28, -32), 2.5, 12, 140, (2 * a, 1.5 * a, 1.5 * a, 2 * a), mix=a)])
simple("Upward compressor", "Only lifts what's quiet.", lambda a: [COMP(-30, 2.5, 8, 10, 160, 0, a, 0, 1, 0, 12 * a)])
simple("Everything at once", "Up and down, in four bands, without mercy.", lambda a: [MB((-32, -32, -34, -38), 5, 4, 60, (4 * a, 4 * a, 4 * a, 5 * a), up=18 * a, mix=a)], 40)
simple("Wake up flat masters", "Gives squashed recordings some movement.", lambda a: [COMP(-18, .7, 6, 2, 90, -2 * a, a, 2), TRANS(5 * a, 0)])
simple("Expander", "Quiet gets quieter.", lambda a: [GATE(-34, 1.6, 4, 30, 200, 18 * a)])
simple("Gate", "Silence between notes.", lambda a: [GATE(-30 - 20 * (1 - a), 6, 1, 60, 120, 60 * a)])

# ---- Loudness
_cat = "Loudness"
add("Louder", "Up, without distortion.", [dB("By", 0, 18, 6)], lambda g: [LIMIT(g, -.8, 90, .2)], level=True)
add("Quieter", "Down, below what the volume knob does.", [dB("By", 0, 30, 10)], lambda g: [EQ(gain=-g)], level=True)
simple("Night", "Loud and quiet are nearer to each other, without bass.", lambda a: [EQ((LS, 100, -6 * a, .7)), COMP(-34, 4, 10, 8, 260, 8 * a, a, 0, 1), LIMIT(0, -6 * a, 120)])
simple("Neighbours", "Hardly any bass, hardly any peaks.", lambda a: [EQ((LS, 140, -12 * a, .8)), TRANS(-6 * a, 0, 30, 200), COMP(-30, 4, 8, 5, 220, 5 * a, a)])
simple("Car", "For driving: quiet parts above the noise of the road.", lambda a: [COMP(-34, 3, 10, 12, 320, 8 * a, a, 0, 1), EQ((LS, 80, 3 * a, .7), (PK, 2500, 2 * a, .7))])
simple("Train", "For headphones that don't keep noise out.", lambda a: [COMP(-32, 3.5, 10, 10, 260, 8 * a, a, 0, 1), EQ((LS, 200, 2 * a, .7), (PK, 1800, 3 * a, .6))])
simple("Even level", "Songs and parts of songs at the same level.", lambda a: [AGC(-18, 3, 14 * a, 14 * a)])
simple("Even level, quick", "Within a second.", lambda a: [AGC(-18, .7, 12 * a, 14 * a)])
simple("Loudness at low volume", "Bass and treble as the ear needs them when it's quiet.", lambda a: [EQ((LS, 90, 11 * a, .55), (PK, 3500, -1 * a, .7), (HS, 10000, 5 * a, .6))])
simple("Broadcast", "As even and full as a radio station.", lambda a: [AGC(-19, 1.5, 10 * a, 10), MB((-28, -28, -30, -34), 3, 6, 110, (3 * a, 2 * a, 3 * a, 4 * a), mix=a), LIMIT(3 * a, -1, 70, .2)])
simple("Maximizer", "As loud as it gets.", lambda a: [MB((-24, -24, -26, -30), 2.2, 8, 100, (2 * a, 2 * a, 2 * a, 2 * a), mix=a), LIMIT(8 * a, -.8, 60, .5)])
simple("Safe ears", "Never louder than this, gently.", lambda a: [COMP(-18, 5, 10, 10, 200, 0, a, 0, 1), LIMIT(0, -3 - 9 * a, 120)])
simple("Dialogue and effects", "For films: whispers up, explosions down.", lambda a: [CENTER(4 * a, 0, 150, 7000, 1.4), COMP(-28, 5, 8, 3, 240, 4 * a, a, 3, 0)])

# ---- Stereo
_cat = "Stereo"
add("Wider", "The sides come forward.", [A()], lambda a: [WIDE(1, 1 + .7 * a, 1 + .9 * a, 180, 3000)])
add("Narrower", "Nearer together.", [A()], lambda a: [WIDE(1 - a, 1 - a, 1 - a)])
simple("Wide highs", "Only the highs spread.", lambda a: [WIDE(.9, 1, 1 + 1.3 * a, 200, 3500)])
simple("Wide middle", "Only the middle.", lambda a: [WIDE(1, 1 + 1.1 * a, 1, 250, 5000)])
simple("Stereo out of mono", "Spreads old recordings over both sides.", lambda a: [PSEUDO(.75 * a, .5)])
simple("Stereo out of mono, wide", "More of it.", lambda a: [PSEUDO(.9 * a, .9, 120), HAAS(14, .25 * a)])
add("Late side", "A few milliseconds make it wide. In mono nothing is lost.", [A(), ms("Late", 3, 35, 14)], lambda a, t: [HAAS(t, .7 * a)])
simple("Three-dimensional", "Depth and width from tiny reflections.", lambda a: [HAAS(9, .25 * a, 300, 8000), HAAS(23, .18 * a, 400, 6000, 1), WIDE(1, 1.1, 1 + .3 * a)])
simple("Surround from stereo", "What's on the sides goes behind you.", lambda a: [EQ((PK, 3000, 1.5 * a, .8), mode=2), HAAS(17, .4 * a, 250, 6500), VERB(.45, .5, 5000, 14, .12 * a, 1, .3)])
add("Turn", "Turns the whole stage left or right.", [Slider("By", -40, 40, 10, "°")], lambda t: [WIDE(turn=t)])
simple("Middle up", "Voices, bass and drums forward.", lambda a: [WIDE(m=5 * a, s=-2 * a)])
simple("Sides up", "Room, choirs and guitars forward.", lambda a: [WIDE(m=-2 * a, s=5 * a)])
simple("Bright sides", "Air only at the edges.", lambda a: [EQ((HS, 6000, 5 * a, .7), mode=2)])
simple("Dark sides", "The edges step back.", lambda a: [EQ((HS, 4000, -6 * a, .7), (LS, 200, 2 * a, .7), mode=2)])
simple("Mono", "Both sides the same.", lambda a: [WIDE(1 - a, 1 - a, 1 - a)], 100)
simple("Left and right exchanged", "For headphones put on the wrong way.", lambda a: [ALIGN(swap=1)], 100)
simple("Only the sides", "What differs between left and right.", lambda a: [WIDE(m=-60 * a)], 100)
add("Left to right", "Delays one side: for sitting off the middle.", [Slider("Left", 0, 12, 0, "ms"), Slider("Right", 0, 12, 1.5, "ms")], lambda l, r: [ALIGN(l, r)])
simple("Polarity, left", "Turns the left channel over: for a cable the wrong way round.", lambda a: [ALIGN(il=1)], 100)

# ---- Headphones
_cat = "Headphones"
simple("Loudspeakers in front", "Two loudspeakers at 30 degrees, through headphones.", lambda a: [SPK(30, a, 0, 1, 1)], 80)
simple("Loudspeakers in a room", "With the room around them.", lambda a: [SPK(30, a, .45, 1, 1)], 80)
simple("Near monitors", "Close, at a desk.", lambda a: [SPK(24, a, .22, .45, 1.5)], 80)
simple("Wide loudspeakers", "Further apart.", lambda a: [SPK(50, a, .3, 1.2, 1)], 80)
simple("Large room", "Far walls.", lambda a: [SPK(32, a, .6, 2.4, 0)], 80)
simple("Concert seat", "A stage ahead, a hall around.", lambda a: [SPK(38, a, .5, 2.0, 0), VERB(1.4, 1.8, 5000, 22, .16 * a, 1, .2)], 70)
simple("Cinema seat", "A wide screen.", lambda a: [SPK(44, a, .4, 1.8, .5), EQ((LS, 60, 4 * a, .8))], 70)
simple("Gentle crossfeed", "Takes the edge off hard left and right.", lambda a: [SPK(30, .45 * a, 0, 1, .8, .7)])
simple("Out of the head", "Further away from the ears.", lambda a: [SPK(26, .7 * a, .3, .8, .8), HAAS(7, .12 * a, 500, 7000)])
simple("Around the head", "The music circles slowly. Bass stays.", lambda a: [ORBIT(.09, a, 0, .6, 110)], 90)
add("Around the head, adjustable", "How fast, and how far.", [A(90), Hz("Turns a second", .02, .8, .14)], lambda a, h: [ORBIT(h, a, 0, .6, 110)])
simple("To and fro", "From one ear to the other and back.", lambda a: [ORBIT(.12, a, 1, .4, 110)], 90)
simple("Figure of eight", "A path you can't foresee at first.", lambda a: [ORBIT(.08, a, 3, .6, 110)], 90)
simple("Wandering", "No path at all.", lambda a: [ORBIT(.12, a, 2, .6, 110)], 90)
simple("Closed-back correction", "Less boom, more air: for closed headphones.", lambda a: [EQ((PK, 110, -4 * a, .8), (PK, 3000, 2 * a, .9), (HS, 10000, 3 * a, .7))])
simple("Open-back bass", "What open headphones lack below.", lambda a: [EQ((LS, 75, 7 * a, .75), (PK, 200, -1.5 * a, .9))])
simple("Earbud correction", "Fuller, less sharp: for small earphones.", lambda a: [EQ((LS, 110, 5 * a, .7), (PK, 3000, -3 * a, 1.1), (PK, 6500, -3 * a, 1.5))])
simple("Softer ear peak", "Where most ears are most easily tired.", lambda a: [EQ((PK, 3000, -4 * a, 1.2), (PK, 8000, -3 * a, 2))])
simple("Head-shadow stereo", "Width as the head makes it.", lambda a: [SPK(90, .6 * a, 0, 1, 1)])

# ---- Loudspeakers
_cat = "Loudspeakers"
simple("Out of the box", "For two loudspeakers near together: each ear hears mainly its own.", lambda a: [XTC(80, 6 - 3.5 * a)])
simple("Out of the laptop", "The same for laptops.", lambda a: [XTC(55, 5.5 - 3 * a, 350, 6000), EQ((PK, 200, 2 * a, .8))])
simple("Laptop", "Makes the most of small loudspeakers.", lambda a: [PBASS(160, a, .6, .5), EQ((PK, 400, 2 * a, .8), (PK, 2800, 2 * a, .9)), COMP(-22, 2.5, 8, 5, 120, 3 * a, a)])
simple("Phone loudspeaker", "Clear and as full as it can be.", lambda a: [PBASS(260, a, 1 - .8 * a, .5), EQ((PK, 3500, -2 * a, 1)), COMP(-24, 3, 6, 4, 110, 4 * a, a)])
simple("Television", "For flat screens: voices clear, bass heard.", lambda a: [PBASS(130, .8 * a, .9, .6), EQ((PK, 300, -3 * a, .9), (PK, 2800, 4 * a, .8))])
simple("Bookshelf", "Fills in the lowest octave a little.", lambda a: [EQ((LS, 60, 5 * a, .8)), PBASS(70, .4 * a, 1, .6)])
simple("Subwoofer", "Gives one something to do.", lambda a: [SUB(80, .7 * a, .2), EQ((LS, 45, 4 * a, .8))])
simple("Close to the wall", "Less of the bass a wall adds.", lambda a: [EQ((LS, 130, -6 * a, .7))])
simple("In a corner", "Less of the bass a corner adds.", lambda a: [EQ((LS, 110, -9 * a, .7), (PK, 60, -3 * a, 1.2))])
simple("On a desk", "Takes away what the desk reflects.", lambda a: [EQ((PK, 180, -4 * a, 1.1), (PK, 1200, -1.5 * a, 1.2))])
simple("Bright room", "For bare walls and glass.", lambda a: [EQ((HS, 4500, -5 * a, .6), (PK, 2500, -1.5 * a, .9))])
simple("Soft room", "For carpets and curtains.", lambda a: [EQ((HS, 5000, 4 * a, .6))])
simple("Far away", "When you sit in the next room.", lambda a: [EQ((PK, 2500, 4 * a, .7), (LS, 100, -3 * a, .7)), COMP(-26, 3, 8, 8, 180, 4 * a, a)])
simple("Party", "Bass, punch, everything to the front.", lambda a: [EQ((LS, 70, 6 * a, .8), (HS, 8000, 3 * a, .7)), COMP(-20, 3, 6, 10, 110, 4 * a, a), LIMIT(3 * a, -1, 70, .2)])
simple("Protect small speakers", "Keeps strong bass away from them.", lambda a: [EQ((HP, 60 + 80 * a, 0, .7)), LIMIT(0, -2, 80)])
simple("Guitar cabinet", "As through a guitar amplifier's loudspeaker.", lambda a: [EQ((HP, 90, 0, .7), (PK, 130, 4 * a, 1.2), (PK, 450, -4 * a, .9), (PK, 2700, 6 * a, 1.1), (LP, 5200, 0, .9), (LP, 5200, 0, .7))], 100)
simple("Horn loudspeaker", "Loud, forward, from a stadium.", lambda a: [EQ((HP, 180, 0, .7), (PK, 1200, 6 * a, .8), (PK, 3500, 4 * a, 1.2), (LP, 8500, 0, .7)), SHAPE(0, 4 * a, 0, 0, .5)], 100)
add("Impulse file", "Through a room, cabinet or headphone correction of your own: a recording of its impulse (WAV, FLAC).", [A(60), Slider("Original", 0, 100, 100), ms("Late", 1, 150, 1)], lambda a, d, t: [CONV(1.2 * a, d, t)], file=True)

# ---- Rooms
_cat = "Rooms"


def room(name, text, size, t, damp, pre, wet, early=.25, mod=.15, lo=120, hi=14000, width=1.0, d=40, **k):
    add(name, text, [A(d), Slider("Length", 20, 300, 100)], lambda a, n: [VERB(size, t * n, damp, pre, wet * a * 2, 1, early, mod, lo, hi, width, **k)])


room("Small room", "A living room.", .35, .45, 5500, 3, .30, .5)
room("Wooden room", "Panels and a floor of boards.", .5, .7, 4500, 5, .28, .45)
room("Studio", "A room built for recording.", .45, .5, 7500, 6, .25, .4)
room("Chamber", "For a string quartet.", .75, 1.1, 6500, 12, .26, .35)
room("Club", "Low ceiling, people.", .7, .8, 3800, 8, .30, .4)
room("Theatre", "Velvet and height.", 1.1, 1.3, 4200, 18, .26, .3)
room("Concert hall", "Two seconds, warm.", 1.7, 2.2, 5200, 24, .24, .2)
room("Opera house", "Wider and drier.", 1.5, 1.7, 5000, 20, .22, .25)
room("Large hall", "Three seconds.", 2.2, 3.0, 5000, 30, .24, .15)
room("Church", "Stone, high above.", 2.4, 4.0, 4200, 34, .24, .12)
room("Cathedral", "Seven seconds.", 3.0, 7.0, 3600, 45, .24, .08)
room("Stadium", "Far away and wide.", 3.0, 3.6, 3000, 80, .24, .25)
room("Arena", "A little smaller.", 2.6, 2.6, 3600, 55, .26, .25)
room("Cave", "Wet rock.", 1.9, 4.6, 2600, 28, .30, .3, width=1.2)
room("Tunnel", "A long one.", 1.4, 3.2, 2200, 12, .34, .6, width=.5)
room("Bathroom", "Tiles.", .3, 1.2, 12000, 1, .30, .7, lo=250)
room("Stairwell", "Concrete, up and up.", .9, 2.6, 7000, 6, .30, .55)
room("Car park", "Low, long, empty.", 1.6, 3.0, 3200, 20, .30, .5)
room("Swimming pool", "Indoors, on a weekday.", 1.8, 3.4, 5500, 22, .30, .4)
room("Forest", "Only a few answers.", 1.2, .9, 2600, 30, .24, .3, diff=.5, width=1.3)
room("Canyon", "Late and far.", 3.2, 2.4, 2800, 160, .26, .5, diff=.4)
room("Plate", "A sheet of steel, as in old studios.", .55, 2.0, 9000, 2, .26, 0, .3)
room("Bright plate", "Sharper.", .45, 1.7, 14000, 1, .24, 0, .3, lo=300)
room("Dark plate", "Softer.", .6, 2.4, 3600, 4, .28, 0, .3)
room("Spring tank, deep", "Not a room at all.", .25, 1.6, 4000, 1, .22, 0, .6)
room("Shimmer", "An octave rises out of it.", 2.0, 5.0, 6500, 20, .24, 0, .4, shimmer=.8)
room("Ice", "Shimmer, thin and cold.", 1.6, 6.0, 12000, 10, .22, 0, .4, lo=600, shimmer=.9)
room("Cloud", "No beginning, no end.", 3.2, 12.0, 4500, 40, .24, 0, .6)
room("Infinite", "It hardly fades.", 2.8, 60.0, 5500, 20, .12, 0, .6)
room("Gated", "Cut off, as in the eighties.", 1.0, 2.5, 8000, 2, .50, .4, cut=180)
room("Behind the voice", "Steps back while something plays.", 1.6, 2.6, 5000, 25, .34, .1, duck=.85)
room("Slap room", "One short answer.", .28, .25, 7000, 18, .40, .7)
add("Springs", "Two springs in a box, as in guitar amplifiers.", [A(40), sec("Length", .4, 4, 1.8)], lambda a, t: [SPRING(t, 42, .9 * a)])
add("Own room", "Everything by hand.", [A(40), Slider("Size", 20, 320, 120), sec("Length", .2, 15, 2), Hz("Damping", 1000, 16000, 6000), ms("Before", 1, 200, 20)], lambda a, s, t, d, p: [VERB(s, t, d, p, .5 * a, 1, .2)])

# ---- Echo
_cat = "Echo"


def echo(name, text, l, r, fb, across=0.0, lo=120, hi=7000, wow=0.0, warm=0.0, wet=.5, d=45, duck=0.0):
    add(name, text, [A(d), Slider("Time", 30, 250, 100), Slider("Again", 0, 95, round(fb * 100))], lambda a, t, f: [DELAY(l * t, r * t, f, across, lo, hi, wet * 2 * a, wow, warm, duck)])


echo("Slapback", "One quick answer, as in rock and roll.", 110, 118, .05)
echo("Echo", "Plain and clear.", 360, 360, .35)
echo("Ping-pong", "From side to side.", 330, 330, .5, 1.0)
echo("Tape echo", "Warm, not quite steady.", 380, 390, .45, 0, 180, 3800, .5, .7)
echo("Tape echo, worn", "Very old tape.", 420, 440, .55, .3, 250, 2400, 1.4, .9)
echo("Bucket brigade", "Dark and soft.", 300, 305, .45, 0, 100, 2600, .25, .5)
echo("Wide echo", "Different left and right.", 290, 430, .4, .2)
echo("Dotted", "Three against four.", 375, 500, .42, .4)
echo("Canyon echo", "Late, far, darker each time.", 820, 900, .5, .5, 200, 2600)
echo("Dub", "Long, thick, endless.", 520, 530, .78, .6, 220, 2200, .8, .9, .45)
echo("Echo behind the voice", "Only in the gaps.", 400, 420, .45, .5, 200, 5000, 0, .2, .6, 50, .9)
echo("Telephone echo", "A thin answer.", 450, 450, .4, 0, 500, 2800)
echo("Robot hall", "Very short, ringing.", 28, 31, .72, 0, 200, 9000)
add("Multi-tap", "A row of answers, left and right.", [A(45), ms("Apart", 20, 250, 85), Slider("How many", 2, 14, 7, "")], lambda a, t, n: [TAPS(round(n), t, .78, 1, 6500, 1.1 * a)])
add("Scattered", "Many small answers at once.", [A(45)], lambda a: [TAPS(14, 31, .86, 1.0, 8000, .9 * a)])
add("Backwards", "Every answer runs backwards.", [A(55), ms("Length", 120, 1500, 520)], lambda a, t: [REVERSE(t, 1.2 * a)])
add("Only backwards", "And nothing else.", [ms("Length", 120, 1500, 700)], lambda t: [REVERSE(t, 1.4), WIDE(1, 1, 1)])
add("Own echo", "Everything by hand.", [A(45), ms("Left", 10, 1500, 375), ms("Right", 10, 1500, 500), Slider("Again", 0, 95, 40), Slider("Across", 0, 100, 30), Hz("Up to", 800, 16000, 6000)], lambda a, l, r, f, c, h: [DELAY(l, r, f, c, 100, h, a)])

# ---- Movement
_cat = "Movement"


def move(name, text, hz, fn, d=50, lo=.02, hi=12):
    add(name, text, [A(d), Hz("Speed", max(lo, hz / 8), min(hi * 4, hz * 8), hz)], fn)


move("Chorus", "Several players instead of one.", .6, lambda a, h: [CHORUS(3, h, 3, 12, 0, 1, .7 * a)])
move("Wide chorus", "From edge to edge.", .4, lambda a, h: [CHORUS(4, h, 5, 18, 0, 2, .8 * a)])
move("Ensemble", "A whole section of strings.", .75, lambda a, h: [CHORUS(6, h, 4, 10, 0, 1.5, .8 * a, 1 - .3 * a)])
move("Doubling", "Every note twice.", .25, lambda a, h: [CHORUS(2, h, 1.2, 24, 0, 2, .8 * a)])
move("Flanger", "A jet passes.", .18, lambda a, h: [CHORUS(1, h, 3.5, .5, .6, .4, .8 * a)])
move("Deep flanger", "A larger one.", .08, lambda a, h: [CHORUS(1, h, 8, .6, .78, .6, .9 * a)])
move("Through-zero flanger", "Right through the middle.", .12, lambda a, h: [CHORUS(1, h, 4, .02, -.4, .3, a)])
move("Metal flanger", "Rings like a pipe.", .05, lambda a, h: [CHORUS(1, h, 1.4, .8, .9, .2, .7 * a)])
move("Phaser", "Four notches wander.", .3, lambda a, h: [PHASER(4, h, 1.3, 800, .4, .4, a)])
move("Deep phaser", "Twelve.", .18, lambda a, h: [PHASER(12, h, 1.8, 900, .5, .6, a)])
move("Slow phaser", "Once in twenty seconds.", .05, lambda a, h: [PHASER(8, h, 2.0, 700, .6, .5, a)])
move("Vibrato", "The pitch sways.", 5.2, lambda a, h: [CHORUS(1, h, 1.6 * a, 3, 0, 0, 1, 0, 0)])
move("Slow vibrato", "Seasick.", .8, lambda a, h: [CHORUS(1, h, 5 * a, 6, 0, 0, 1, 0, 0)])
move("Tremolo", "The level sways.", 4.5, lambda a, h: [TREM(h, a)])
move("Hard tremolo", "On and off.", 6, lambda a, h: [TREM(h, a, 2, 0, 0, 3)])
move("Harmonic tremolo", "Lows and highs by turns.", 4, lambda a, h: [TREM(h, a, 0, 0, 800)])
move("Auto-pan", "From left to right.", .35, lambda a, h: [TREM(h, a, 0, .5)])
move("Quick auto-pan", "Faster.", 3, lambda a, h: [TREM(h, a, 1, .5)])
move("Random pan", "Wherever it likes.", 1.5, lambda a, h: [TREM(h, a, 4, .5)])
move("Pumping", "As if a kick drum pushed everything away.", 2.1, lambda a, h: [TREM(h, a, 3, 0, 0, 4)])
move("Chopper", "Pieces in time.", 8, lambda a, h: [TREM(h, a, 2, 0, 0, 1.5)])
simple("Rotating speaker, slow", "The cabinet of an organ.", lambda a: [ROTARY(0, .8, .1, .2, a)], 80)
simple("Rotating speaker, fast", "The same, switched over.", lambda a: [ROTARY(1, .9, .1, .25, a)], 80)
move("Filter sweep", "Opens and closes.", .12, lambda a, h: [FILTER(0, 1200, 1.4, h, 2.6 * a)])
move("Band sweep", "Only a piece of it at a time.", .1, lambda a, h: [FILTER(2, 1000, 1.2, h, 2.2, 0, 8, 160, a)])
move("Notch sweep", "A hole that wanders.", .15, lambda a, h: [FILTER(3, 1000, .6, h, 2.4, 0, 8, 160, a)])
simple("Wah", "Opens with every note.", lambda a: [FILTER(2, 350, 2.2, 0, 0, 3.2, 10, 180, .85 * a)])
simple("Wah, downwards", "Closes with every note.", lambda a: [FILTER(0, 5000, 1.6, 0, 0, -3.4, 8, 220, a)])
simple("Opens when loud", "Dark when quiet.", lambda a: [FILTER(0, 900, .8, 0, 0, 4.4, 20, 400, a, 1)])

# ---- Old machines
_cat = "Old machines"
simple("Vinyl", "A record: dust, crackle, a little wow.", lambda a: [WOW(.3 * a, .55, .02, 8, .1, .5 * a), SHAPE(2, 2 + 4 * a, .03, 15000, .6), EQ((HP, 32, 0, .7), (HS, 11000, -3 * a, .7)), NOISE(3, -44 + 14 * a, 11000)])
simple("Old vinyl", "One that was played a lot.", lambda a: [WOW(.8 * a, .55, .05, 8, .3, 1.2 * a), SHAPE(2, 4 + 6 * a, .06, 9000, .8), EQ((HP, 70, 0, .7), (HS, 7000, -5 * a, .7)), NOISE(3, -36 + 14 * a, 8000)])
simple("Shellac", "78 turns a minute.", lambda a: [EQ((HP, 220, 0, .8), (PK, 1500, 4 * a, .8), (LP, 4800, 0, .8), (LP, 4800, 0, .8)), SHAPE(0, 8 * a, .1, 0, .8), NOISE(3, -30 + 14 * a, 6000), NOISE(6, -40 + 12 * a, 6000), WIDE(0, 0, 0)], 60)
simple("Gramophone", "Through a horn.", lambda a: [EQ((HP, 350, 0, .9), (PK, 900, 7 * a, 1.4), (PK, 2200, 4 * a, 1.6), (LP, 3600, 0, .9), (LP, 3600, 0, .8)), SHAPE(6, 4 * a, .1, 0, .5), NOISE(3, -32 + 14 * a, 4500), WOW(1.2 * a, .9, .1, 9, .4), WIDE(0, 0, 0)], 60)
simple("Wax cylinder", "Older still.", lambda a: [EQ((HP, 450, 0, .9), (PK, 1100, 8 * a, 1.6), (LP, 2600, 0, 1), (LP, 2600, 0, .9)), WOW(3 * a, 1.7, .2, 11, .8), NOISE(6, -34 + 14 * a, 3600), NOISE(3, -30 + 12 * a, 3600), WIDE(0, 0, 0)], 60)
simple("Cassette", "Hiss, flutter, soft highs.", lambda a: [WOW(.6 * a, .7, .10 * a, 9, .4), SHAPE(2, 3 + 6 * a, .02, 12500, .8), EQ((HP, 40, 0, .7), (PK, 100, 2 * a, .9), (HS, 8500, -4 * a, .7)), NOISE(6, -54 + 14 * a, 12000)])
simple("Chewed cassette", "The machine was hungry.", lambda a: [WOW(4 * a, .4, .4 * a, 6, 3 * a), SHAPE(2, 8 * a + 2, .05, 7000, 1), EQ((HS, 4500, -7 * a, .7)), TREM(.6, .25 * a, 4, .2, 0, 30), NOISE(6, -44 + 12 * a, 9000)])
simple("Reel to reel", "Wide tape, quick turns.", lambda a: [WOW(.15 * a, .5, .03 * a, 12, .1), SHAPE(2, 4 + 5 * a, .02, 18000, .7), EQ((PK, 60, 2.5 * a, .9), (HS, 14000, 1.5 * a, .7))])
simple("Wobbly reel", "Needs a service.", lambda a: [WOW(2.2 * a, .35, .2 * a, 5, 1.2)])
simple("Medium wave", "A station at night.", lambda a: [EQ((HP, 180, 0, .8), (LP, 4200, 0, .8), (LP, 4200, 0, .8), (PK, 1200, 3 * a, .8)), COMP(-26, 5, 4, 3, 90, 5 * a, a), NOISE(0, -46 + 14 * a, 4500), WIDE(0, 0, 0)], 60)
simple("Short wave", "From another continent.", lambda a: [EQ((HP, 300, 0, .8), (LP, 3200, 0, .8), (LP, 3200, 0, .8)), TREM(.11, .5 * a, 4, 0, 0, 200), SHIFT(0, 1, 1, .07, 4 * a), NOISE(0, -38 + 14 * a, 3600), PHASER(4, .07, 1.6, 900, .3, 0, .8 * a), WIDE(0, 0, 0)], 60)
simple("FM radio", "Dense and bright.", lambda a: [MB((-26, -26, -28, -32), 3, 5, 100, (3 * a, 2 * a, 3 * a, 5 * a), mix=a), EQ((LP, 15000, 0, .8)), NOISE(0, -66 + 14 * a, 14000)])
simple("Transistor radio", "In a kitchen.", lambda a: [EQ((HP, 240, 0, .9), (PK, 900, 5 * a, 1.2), (PK, 2600, 4 * a, 1.2), (LP, 5200, 0, .8)), SHAPE(0, 5 * a, 0, 0, .6), WIDE(0, 0, 0)], 70)
simple("Car radio, 1970", "One loudspeaker in the dashboard.", lambda a: [EQ((HP, 140, 0, .8), (PK, 220, 4 * a, 1), (PK, 2400, 4 * a, .9), (LP, 6500, 0, .8)), SHAPE(0, 6 * a, .05, 0, .5), WIDE(0, 0, 0)], 70)
simple("Telephone", "A call.", lambda a: [EQ((HP, 320, 0, .9), (HP, 320, 0, .8), (PK, 1600, 3 * a, 1), (LP, 3400, 0, .9), (LP, 3400, 0, .8)), CRUSH(8, 8000, .8 * a, .9), WIDE(0, 0, 0)], 80)
simple("Megaphone", "Attention please.", lambda a: [EQ((HP, 450, 0, 1), (PK, 1400, 8 * a, 1.2), (LP, 3800, 0, 1)), SHAPE(0, 18 * a, .1, 0, 1), WIDE(0, 0, 0)], 70)
simple("Walkie-talkie", "Over.", lambda a: [EQ((HP, 500, 0, 1), (PK, 1800, 6 * a, 1.2), (LP, 2800, 0, 1), (LP, 2800, 0, .8)), SHAPE(3, 14 * a, 0, 0, 1), CRUSH(7, 9000, .6 * a, .5), NOISE(0, -44 + 12 * a, 3000, .4), WIDE(0, 0, 0)], 70)
simple("Intercom", "Who is it?", lambda a: [EQ((HP, 400, 0, .9), (PK, 1100, 6 * a, 1.6), (LP, 3000, 0, .9)), NOISE(4, -44 + 12 * a, 2000), WIDE(0, 0, 0)], 70)
simple("Early sampler", "Twelve bits.", lambda a: [CRUSH(12, 26000, a), EQ((LP, 13000, 0, .8))], 100)
simple("Eight bits", "A home computer.", lambda a: [CRUSH(8, 16000, a, .3)], 80)
simple("Four bits", "A hand-held one.", lambda a: [CRUSH(4, 11025, a)], 70)
add("Bits and samples", "By hand.", [Slider("Bits", 2, 16, 8, ""), Hz("Samples", 1500, 44100, 14000), A(100)], lambda b, r, a: [CRUSH(b, r, a)])
simple("Video tape", "The sound of an old film at home.", lambda a: [WOW(.9 * a, .8, .12 * a, 10, .3), EQ((HP, 90, 0, .7), (LP, 9000, 0, .7)), NOISE(6, -48 + 12 * a, 9000), NOISE(4, -60 + 12 * a, 400), COMP(-24, 2.5, 6, 10, 160, 2 * a, a)])
simple("Cinema, 1935", "Optical sound.", lambda a: [EQ((HP, 110, 0, .8), (PK, 2200, 4 * a, .8), (LP, 5800, 0, .8), (LP, 5800, 0, .7)), SHAPE(0, 6 * a, .08, 0, .7), NOISE(6, -46 + 12 * a, 6000), WOW(.5 * a, .4, .06, 24, .2), WIDE(0, 0, 0)], 60)
simple("Dictation machine", "Thin and eager.", lambda a: [EQ((HP, 300, 0, .9), (LP, 4000, 0, .9)), COMP(-34, 8, 2, 2, 260, 10 * a, a), NOISE(6, -44 + 12 * a, 4500), WIDE(0, 0, 0)], 60)
simple("Music box", "From far away, small.", lambda a: [EQ((HP, 500, 0, .8), (PK, 2500, 4 * a, .8)), PITCH(12, 12, 40, .5 * a, 1 - .3 * a), VERB(.5, 1.4, 9000, 4, .2 * a, 1, .1)])

# ---- Repair
_cat = "Repair"
REMASTER = "remaster"
add("Remaster", "Listens to each song for clicks, hum, hiss, rumble, a muddy or dull sound, harsh “s” sounds and stereo faults, and "
    "mends only what it finds. A song without any plays untouched. What counts: Settings → Music.",
    [A(60, "Strength")], lambda a: [])
add("Clicks out", "Mends clicks and crackle of records.", [A(50, "Eagerness")], lambda a: [CLICK(a, .6)])
add("Crackle out", "The finer ones.", [A(60, "Eagerness")], lambda a: [CLICK(.4 + .6 * a, .25)])
add("Hiss out", "Takes away even noise, as from tapes.", [dB("By", 0, 30, 12)], lambda g: [DENOISE(g, 3, 1500, .6)])
add("Noise out", "The same over all frequencies.", [dB("By", 0, 30, 12)], lambda g: [DENOISE(g, 3, 0, .6)])
add("Strong noise out", "For very noisy recordings. Music suffers a little.", [dB("By", 6, 40, 24)], lambda g: [DENOISE(g, 6, 0, .75)])
add("Hum out, 50 Hz", "Hum of the mains in Europe, Asia and Africa.", [Slider("Overtones", 1, 14, 6, "")], lambda n: [HUM(50, n, 18)])
add("Hum out, 60 Hz", "Hum of the mains in America.", [Slider("Overtones", 1, 14, 6, "")], lambda n: [HUM(60, n, 18)])
add("Rumble out", "From turntables and wind.", [Hz("Below", 20, 120, 45)], lambda f: [EQ((HP, f, 0, .54), (HP, f, 0, 1.3)), WIDE(0, 1, 1, 120)])
simple("Silence between", "Quiet noise goes when nothing plays.", lambda a: [GATE(-52, 2.5, 3, 120, 300, 30 * a)])
simple("Softer distortion", "Rounds the edges of overdriven recordings.", lambda a: [EQ((HS, 4500, -6 * a, .6), (PK, 2800, -2 * a, 1)), DYN(5000, -30, -8 * a, .8, HS, .8)])
simple("Squeal out", "Finds and turns down a single high tone.", lambda a: [DYN(7500, -44, -14 * a, 3, PK, 1), DYN(10500, -48, -14 * a, 3, PK, 1), DYN(5000, -42, -10 * a, 3, PK, 1)])
add("Old highs back", "For dull tapes: lifts and fills.", [A()], lambda a: [EQ((HS, 5000, 8 * a, .6)), EXC(5000, 4, .6 * a, .4), DENOISE(6 * a, 2, 5000, .6)])
simple("Low bit rate", "Smooths what small files gurgle.", lambda a: [SPECTRAL(0, .35 * a, .6 * a), EQ((HS, 9000, -3 * a, .7)), EXC(8000, 4, .5 * a, .5)])
simple("One side is louder", "Evens left and right by hand: see also Balance.", lambda a: [ALIGN(gl=12 * a - 6, gr=6 - 12 * a)])
simple("Offset out", "Removes a constant that has got into the recording.", lambda a: [EQ((HP, 6, 0, .7))], 100)
simple("Less room", "Takes echo out of a recording.", lambda a: [TRANS(0, -16 * a, 200, 0), DENOISE(5 * a, 2, 200, .8)])
simple("Wind out", "From recordings outdoors.", lambda a: [EQ((HP, 90 + 80 * a, 0, .7), (HP, 90 + 80 * a, 0, .7)), DYN(160, -30, -12 * a, .7, LS, 1, 5, 120)])

# ---- Pitch
_cat = "Pitch"
add("Octave below", "Beside the original.", [A(50)], lambda a: [PITCH(-12, -12, 70, .9 * a, 1)])
add("Octave above", "Beside the original.", [A(50)], lambda a: [PITCH(12, 12, 50, .7 * a, 1)])
add("Both octaves", "An organ.", [A(50)], lambda a: [PITCH(-12, 12, 60, .7 * a, 1)])
add("Fifth above", "Power.", [A(50)], lambda a: [PITCH(7, 7, 55, .7 * a, 1)])
add("Fourth below", "Weight.", [A(50)], lambda a: [PITCH(-5, -5, 60, .7 * a, 1)])
add("Major third", "Sweet.", [A(50)], lambda a: [PITCH(4, 4, 55, .7 * a, 1)])
add("Minor third", "Less so.", [A(50)], lambda a: [PITCH(3, 3, 55, .7 * a, 1)])
add("Detune", "Left a little higher, right a little lower.", [Slider("By", 1, 50, 12, "cents")], lambda c: [PITCH(c / 100, -c / 100, 45, .8, .6)])
add("Micro shift", "The classic: wide and shining.", [A(60)], lambda a: [PITCH(.09, -.11, 40, .6 * a, 1, 14)])
add("Higher or lower", "Only the pitch. For whole songs, the Pitch setting in the Sound menu sounds better.", [Slider("Semitones", -12, 12, -2, "")], lambda s: [PITCH(s, s, 85, 1, 0)])
add("432 Hz", "Tunes 440 down to 432.", [], lambda: [PITCH(-.3177, -.3177, 110, 1, 0)])
add("A quarter tone down", "Between the keys.", [], lambda: [PITCH(-.5, -.5, 95, 1, 0)])
add("Choir of octaves", "Below, above, and a hall.", [A(50)], lambda a: [PITCH(-12, 12, 70, .6 * a, 1), VERB(1.8, 3, 6000, 20, .2 * a, 1, .1)])
add("Frequency shift", "Every frequency by so many Hz: not a pitch any more.", [Hz("By", .2, 400, 12), A(100)], lambda h, a: [SHIFT(h, 1, a)])
add("Barber pole", "Rises for ever.", [A(50), Hz("Speed", .05, 3, .25)], lambda a, h: [CHORUS(1, .01, .1, 2, 0, 0, 0, 1, 0), SHIFT(h, 2, .5 * a)])
add("Ring modulator", "Bells and robots.", [A(50), Hz("At", 5, 2500, 180)], lambda a, h: [SHIFT(h, 0, a)])
add("Slow ring", "A heavy beat.", [A(60), Hz("At", 1, 30, 6)], lambda a, h: [SHIFT(h, 0, a)])

# ---- Strange
_cat = "Strange"
simple("Under water", "Deep down.", lambda a: [FILTER(0, 480, 1.2, .13, .5, 0, 8, 160, a, 1), CHORUS(3, .35, 6, 12, 0, 1, .5 * a, 1, 0), VERB(1.2, 2, 1800, 10, .2 * a, 1, .1)], 80)
simple("Behind a door", "Next door, they're dancing.", lambda a: [EQ((LP, 420, 0, .8), (LP, 420, 0, .7), (LS, 80, 3 * a, .7))], 100)
simple("From upstairs", "Through the ceiling.", lambda a: [EQ((LP, 260, 0, .8), (LP, 260, 0, .7), (PK, 70, 5 * a, 1.2)), VERB(.6, .8, 1200, 5, .3 * a, 1, .3)], 100)
simple("In the corridor", "Doors are open, far ahead.", lambda a: [EQ((LP, 2200, 0, .7), (HP, 150, 0, .7)), VERB(.9, 1.8, 3000, 8, .5 * a, .5, .5)], 80)
simple("Dream", "Soft, slow, shimmering.", lambda a: [SPECTRAL(0, .7 * a, .6 * a), VERB(2.2, 5, 5500, 20, .25 * a, 1, 0, .4, shimmer=.5), EQ((HS, 7000, -3 * a, .7))])
simple("Memory", "As you remember it.", lambda a: [WOW(1.8 * a, .4, .06, 6, .6), EQ((HP, 130, 0, .7), (LP, 6500, 0, .7)), VERB(1.6, 3, 3500, 15, .25 * a, 1, .1), NOISE(6, -60 + 10 * a, 7000)])
simple("Mall at night", "Slowed down somewhere else; here with the hall of it.", lambda a: [PITCH(-3, -3, 90, 1, 0), EQ((LP, 9000, 0, .7), (PK, 200, 2 * a, .9)), VERB(2.2, 3.2, 3000, 30, .35 * a, .9, .2)], 60)
simple("Slow and wide", "Lower, with a large hall.", lambda a: [PITCH(-2, -2, 90, 1, 0), VERB(1.8, 3.4, 5000, 20, .3 * a, 1, .1), EQ((LS, 80, 3 * a, .7))], 60)
simple("Quick and bright", "Higher, shining.", lambda a: [PITCH(3, 3, 70, 1, 0), EQ((HS, 8000, 2 * a, .7))], 60)
simple("Blur", "Smears everything over time.", lambda a: [SPECTRAL(0, .4 + .6 * a, .9)])
simple("Ghost", "Only the traces.", lambda a: [SPECTRAL(0, .9, a), SPECTRAL(2, .5 * a, 1)], 60)
simple("Robot", "One pitch for everything.", lambda a: [SPECTRAL(1, a, 1)], 90)
simple("Whisper", "No pitch at all.", lambda a: [SPECTRAL(2, a, 1)], 90)
simple("Hold", "Frequencies stay when they've sounded.", lambda a: [SPECTRAL(4, a, .6)], 60)
simple("Skeleton", "Only the strongest frequencies.", lambda a: [SPECTRAL(5, a, 1)], 60)
simple("Outlines", "Sharpened until it hurts.", lambda a: [SPECTRAL(3, 1.3 * a, 1), EQ(gain=-5 * a)], 60)
add("Strings along", "Strings tuned to a chord sound with it.", [A(45), Hz("Tone", 40, 440, 110), Slider("Chord", 0, 5, 1, "")], lambda a, f, c: [RESON(f, round(c), .95, 4500, .8 * a)])
add("Tuned pipes", "Rings on one note.", [A(45), Hz("Tone", 40, 880, 220)], lambda a, f: [RESON(f, 0, .97, 6000, .7 * a)])
add("Stutter", "Pieces come again by themselves.", [A(40, "How often"), ms("Length", 30, 600, 140)], lambda a, t: [STUTTER(t, 3, a)])
add("Broken machine", "Shorter pieces, more often.", [A(50, "How often")], lambda a: [STUTTER(55, 6, a), CRUSH(10, 18000, .5)])
add("Cloud of grains", "Small pieces of the last second, all at once.", [A(50), Slider("Semitones", -12, 12, 0, "")], lambda a, s: [CLOUD(180, 16, 1.2, s, 1.1 * a)])
add("Dust", "Finer grains.", [A(50)], lambda a: [CLOUD(40, 45, .6, 0, 1.0 * a)])
add("Rising cloud", "Half of them an octave up.", [A(50)], lambda a: [CLOUD(260, 12, 2.0, 12, .9 * a), VERB(2, 4, 7000, 10, .15 * a, 1, 0)])
simple("Alien", "From a saucer.", lambda a: [SHIFT(45, 2, .7 * a, .3, 30), PHASER(10, .6, 1.6, 1200, .6, .6, a)], 60)
simple("Sleeping giant", "Two octaves down, slowly.", lambda a: [PITCH(-24, -24, 120, .9 * a, 1 - .6 * a), VERB(2.6, 5, 2200, 30, .25 * a, 1, .1)], 60)

# ---- Surroundings
_cat = "Surroundings"


def around(name, text, kind, db, tone=14000, width=1.0, d=50, **k):
    add(name, text, [A(d, "How loud")], lambda a: [NOISE(kind, db - 24 + 30 * a, tone, 0, width)], **k)


around("Rain", "On a window.", 7, -28, 12000)
around("Soft rain", "Further away.", 7, -32, 4500)
around("Sea", "Waves come and go.", 10, -24, 9000)
around("Wind", "In the trees.", 8, -22, 4000)
around("Fireplace", "Crackles now and then.", 9, -22, 9000)
around("Fan", "Even, through the night.", 11, -22, 2500)
around("White noise", "All frequencies alike.", 0, -30, 18000)
around("Pink noise", "Softer, as nature likes it.", 1, -26, 16000)
around("Brown noise", "Deep and calm.", 2, -22, 8000)
around("Record crackle", "Only that.", 3, -26, 10000)
around("Tape hiss", "Only that.", 6, -34, 14000)
around("Sea at a distance", "Dark waves.", 10, -22, 1800)
add("Rain and fire", "An evening indoors.", [A(50, "How loud")], lambda a: [NOISE(7, -56 + 30 * a, 5000), NOISE(9, -48 + 30 * a, 8000)])
add("Cabin", "Wind outside, fire inside.", [A(50, "How loud")], lambda a: [NOISE(8, -50 + 30 * a, 1200), NOISE(9, -48 + 30 * a, 8000)])

# ---------------------------------------------------------------------- the processors themselves, for the engineer's view
PROCS: list[Enhancement] = []
OS = ("As it comes", "None", "2 times", "4 times", "8 times", "16 times")
WHERE_NAMES = ("Left and right", "Middle", "Sides", "Left", "Right", "Middle and sides")
EQ_KINDS = ("Off", "Bell", "Low shelf", "High shelf", "Low cut", "High cut", "Band pass", "Notch", "All pass")
EQ_CODES = (-1, PK, LS, HS, HP, LP, BP, NOTCH, ALLPASS)
SLOPES = ("12 dB/oct", "24 dB/oct", "36 dB/oct", "48 dB/oct")
SHAPES = ("Tape", "Valve", "Soft", "Hard clip", "Folding", "Rectifier", "Transistor", "Cubic", "Crossover", "Arc tangent", "Gentle")
P = Slider


def _w(p, where: float) -> list[float]:
    """the settings, with where it works"""
    return (list(p) + [0.0] * WHERE)[:WHERE] + [float(where)]


def proc(kind: int, name: str, text: str, sliders: list, view: str = "", file: bool = False, make=None):
    sliders = list(sliders) + [Slider("Where", 0, 5, 0, "", WHERE_NAMES)]
    PROCS.append(Enhancement("proc-" + slug(name), name, "Processors", text, tuple(sliders),
                             make or (lambda *v, kind=kind: [(kind, _w(v[:-1], v[-1]))]), True, file, True, view))


def bands_of(v) -> list[tuple[int, float, float, float, int]]:
    """The parametric equalizer's bands in use, as (kind, Hz, dB, Q, sections)."""
    out = []
    for b in range(LPB):
        k, f, g, q, sl = v[b * 5:b * 5 + 5]
        code = EQ_CODES[max(0, min(len(EQ_CODES) - 1, int(round(k))))]
        if code >= 0:
            out.append((code, f, g, q, int(round(sl)) + 1 if code in (LP, HP) else 1))
    return out


def sections(bands) -> list[tuple[int, float, float, float]]:
    """...as the equalizer's sections: a cut steeper than 12 dB an octave is Butterworth"""
    out = []
    for code, f, g, q, n in bands:
        for k in range(1, n + 1):
            out.append((code, f, g, q if n == 1 else 1 / (2 * math.cos((2 * k - 1) * math.pi / (4 * n)))))
    return out


def _peq(*v):
    bands, (gain, phase, length, where) = bands_of(v[:LPB * 5]), v[LPB * 5:LPB * 5 + 4]
    if phase >= .5:
        p = [length, gain]
        for b in bands:
            p += list(b)
        return [(LPEQ_, _w(p + [-1, 1000, 0, 1, 1] * (LPB - len(bands)), where))]
    secs, parts = sections(bands), []
    for i in range(0, max(1, len(secs)), EQN):
        chunk, p = secs[i:i + EQN], [0, gain if i == 0 else 0]
        for b in chunk:
            p += list(b)
        parts.append((EQ_, _w(p + [-1, 1000, 0, 1] * (EQN - len(chunk)), where)))
    return parts


_spread = (30, 80, 200, 500, 1000, 2000, 4000, 8000, 12000, 18000)
proc(EQ_, "Parametric equalizer", "Up to ten bands, in natural or linear phase.",
     [s for b in range(LPB) for s in (P(f"Band {b + 1}", 0, 8, 0, "", EQ_KINDS), P(f"Band {b + 1} frequency", 2, 24000, _spread[b], "Hz"),
                                      P(f"Band {b + 1} gain", -30, 30, 0, "dB"), P(f"Band {b + 1} Q", .1, 30, 1, "Q", logs=True),
                                      P(f"Band {b + 1} slope", 0, 3, 0, "", SLOPES))] +
     [P("Output", -24, 24, 0, "dB"), P("Phase", 0, 1, 0, "", ("Natural", "Linear")), P("Length", 0, 2, 1, "", ("Short", "Middle", "Long"))], "eq", make=_peq)
proc(PCOMP_, "Compressor", "With the curve of Giannoulis, Massberg and Reiss: attack and release are what they say.",
     [P("Threshold", -60, 0, -20, "dB"), P("Ratio", 1, 100, 4, ":1", logs=True), P("Knee", 0, 24, 6, "dB"), P("Attack", .01, 300, 10, "ms"),
      P("Release", 1, 3000, 150, "ms"), P("Make-up", -12, 24, 0, "dB"), P("Mix", 0, 100, 100), P("Look ahead", 0, 20, 0, "ms"),
      P("Detector", 0, 1, 0, "", ("Peaks", "RMS")), P("RMS time", 1, 300, 30, "ms"), P("Side chain from", 5, 1000, 5, "Hz", off="all"),
      P("Left and right together", 0, 100, 100), P("Most it takes away", 0, 60, 0, "dB", off="no limit")], "comp")
proc(PLIMIT_, "Limiter", "Nothing goes over its ceiling, between the samples either if asked.",
     [P("Drive", 0, 24, 0, "dB"), P("Ceiling", -12, 0, -1, "dB"), P("Release", 1, 1000, 60, "ms"), P("Look ahead", .1, 20, 5, "ms"),
      P("Between samples", 0, 3, 1, "", ("Not looked at", "4 times", "8 times", "16 times")), P("Left and right together", 0, 100, 100)], "limit")
proc(GATE_, "Gate and expander", "Quieter below its threshold.",
     [P("Threshold", -90, 0, -50, "dB"), P("Ratio", 1, 100, 3, ":1", logs=True), P("Attack", .01, 200, 2, "ms"), P("Hold", 0, 1000, 40, "ms"),
      P("Release", 1, 5000, 150, "ms"), P("Range", -90, 0, -40, "dB")], "gate")
proc(DYN_, "Dynamic band", "A band that moves with the sound: down when loud, or up when quiet.",
     [P("Frequency", 20, 20000, 1000, "Hz"), P("Q", .1, 20, 1, "Q", logs=True), P("Kind", 0, 2, 0, "", ("Bell", "Low shelf", "High shelf")),
      P("Threshold", -80, 0, -30, "dB"), P("Strength", 0, 100, 60), P("Range", -24, 24, -6, "dB"), P("Attack", .1, 500, 4, "ms"),
      P("Release", 5, 3000, 90, "ms")], "dyn")
proc(MB_, "Multiband compressor", "Four bands, each with its own threshold and gain.",
     [P("Low split", 40, 500, 120, "Hz"), P("Middle split", 200, 4000, 800, "Hz"), P("High split", 1500, 16000, 5000, "Hz")] +
     [P(f"Threshold, {b}", -60, 0, -24, "dB") for b in ("low", "low middle", "high middle", "high")] +
     [P("Ratio", .5, 20, 2.5, ":1", logs=True), P("Attack", .1, 300, 12, "ms"), P("Release", 5, 3000, 140, "ms")] +
     [P(f"Gain, {b}", -24, 24, 0, "dB") for b in ("low", "low middle", "high middle", "high")] +
     [P("Upward", 0, 24, 0, "dB"), P("Mix", 0, 100, 100)], "multiband")
proc(COMP_, "Classic compressor", "The one the enhancements use.",
     [P("Threshold", -60, 0, -20, "dB"), P("Ratio", .5, 20, 3, ":1", logs=True), P("Knee", 0, 24, 6, "dB"), P("Attack", .05, 300, 10, "ms"),
      P("Release", 5, 3000, 120, "ms"), P("Make-up", -12, 24, 0, "dB"), P("Mix", 0, 100, 100), P("Look ahead", 0, 20, 0, "ms"),
      P("Detector", 0, 1, 0, "", ("Peaks", "RMS")), P("Side chain from", 5, 1000, 5, "Hz", off="all"), P("Upward", 0, 24, 0, "dB")], "comp")
proc(LIMIT_, "Classic limiter", "The one the enhancements use.",
     [P("Drive", 0, 36, 6, "dB"), P("Ceiling", -24, 0, -1, "dB"), P("Release", 1, 2000, 80, "ms"), P("Softness", 0, 100, 0)], "limit")
proc(SHAPE_, "Saturation", "Bends the wave, with as many samples as you like.",
     [P("Kind", 0, 10, 0, "", SHAPES), P("Drive", -12, 48, 6, "dB"), P("Bias", -1, 1, 0, "±"), P("Low pass", 500, 20000, 500, "Hz", off="none"),
      P("Mix", 0, 100, 100), P("Output", -48, 12, -4.5, "dB"), P("Only above", 10, 2000, 10, "Hz", off="all"), P("Oversampling", 0, 5, 3, "", OS)])
proc(EXC_, "Exciter", "New treble out of the old.",
     [P("From", 1000, 16000, 3500, "Hz"), P("Drive", .5, 12, 3, "x"), P("Amount", 0, 200, 40), P("Even", 0, 100, 40), P("Oversampling", 0, 5, 3, "", OS)])
proc(HARM_, "Overtones", "Second to fifth, one by one.",
     [P("Second", 0, 100, 0), P("Third", 0, 100, 0), P("Fourth", 0, 100, 0), P("Fifth", 0, 100, 0), P("From", 10, 2000, 80, "Hz"),
      P("To", 100, 20000, 6000, "Hz"), P("Oversampling", 0, 5, 3, "", OS)])
proc(TRANS_, "Transients", "Beginnings and ends of notes.",
     [P("Attack", -24, 24, 0, "dB"), P("Sustain", -24, 24, 0, "dB"), P("From", 10, 2000, 10, "Hz", off="all"), P("To", 20, 20000, 20000, "Hz", off="all", off_high=True)])
proc(WIDE_, "Stereo width", "Width in three bands, middle and sides, a turn.",
     [P("Width, low", 0, 300, 100), P("Width, middle", 0, 300, 100), P("Width, high", 0, 300, 100), P("Low split", 40, 1000, 200, "Hz"),
      P("High split", 1000, 16000, 3000, "Hz"), P("Middle", -60, 12, 0, "dB"), P("Sides", -60, 12, 0, "dB"), P("Turn", -180, 180, 0, "°")])
proc(ALIGN_, "Channels", "Each channel's time, level, polarity; or exchanged.",
     [P("Left late by", 0, 100, 0, "ms"), P("Right late by", 0, 100, 0, "ms"), P("Left", -24, 24, 0, "dB"), P("Right", -24, 24, 0, "dB"),
      P("Left polarity", 0, 1, 0, "", ("Normal", "Turned over")), P("Right polarity", 0, 1, 0, "", ("Normal", "Turned over")),
      P("Exchanged", 0, 1, 0, "", ("No", "Yes"))])
proc(AGC_, "Even level", "Slowly up and down to a level.",
     [P("Target", -40, 0, -18, "dB"), P("Time", .1, 10, 2.5, "s"), P("Most up", 0, 30, 12, "dB"), P("Most down", 0, 30, 12, "dB")])
proc(SUB_, "Sub octave", "A tone an octave below the bass.", [P("From", 30, 200, 90, "Hz"), P("Amount", 0, 200, 50), P("Drive", 0, 200, 30)])
proc(PBASS_, "Bass harmonics", "Overtones from which the ear hears bass.",
     [P("Below", 40, 400, 100, "Hz"), P("Amount", 0, 200, 50), P("Real bass kept", 0, 100, 100), P("Even", 0, 100, 60)])
proc(CRUSH_, "Bit crusher", "Fewer bits, fewer samples.", [P("Bits", 1, 24, 8, "bits"), P("Rate", 200, 48000, 11025, "Hz"), P("Mix", 0, 100, 100), P("Curve", 0, 100, 0)])
proc(HAAS_, "Late copy", "A late copy in the sides.",
     [P("Late by", .1, 50, 12, "ms"), P("Amount", 0, 100, 40), P("From", 20, 2000, 200, "Hz"), P("To", 1000, 20000, 9000, "Hz"), P("Other side", 0, 1, 0, "", ("No", "Yes"))])
proc(PSEUDO_, "Stereo from mono", "All-pass filters, apart.", [P("Amount", 0, 100, 60), P("Spread", 0, 100, 50), P("From", 20, 1000, 180, "Hz")])
proc(SPK_, "Loudspeakers on headphones", "As if from two loudspeakers.",
     [P("Angle", 0, 90, 30, "°"), P("Mix", 0, 100, 80), P("Room", 0, 100, 0), P("Size", .2, 4, 1, "x"), P("Brightness", -12, 12, 0, "dB"), P("Head", 0, 100, 100)])
proc(ORBIT_, "Around the head", "Round and round.",
     [P("Speed", .01, 5, .1, "Hz", logs=True), P("Depth", 0, 100, 100), P("Way", 0, 3, 0, "", ("Circle", "To and fro", "At random", "Figure eight")),
      P("Behind is duller", 0, 100, 60), P("Bass stays below", 20, 500, 90, "Hz")])
proc(CENTER_, "Middle and the rest", "What's in the middle, apart from the rest.",
     [P("Middle", -60, 12, 0, "dB"), P("Rest", -60, 12, 0, "dB"), P("From", 20, 2000, 120, "Hz"), P("To", 1000, 20000, 9000, "Hz"), P("Sharpness", .5, 4, 1.6, "x")])
proc(XTC_, "Crosstalk cancelling", "Each ear only its own loudspeaker.",
     [P("Late by", 10, 300, 90, "µs"), P("Less by", 0, 20, 3, "dB"), P("From", 50, 2000, 250, "Hz"), P("To", 1000, 16000, 5000, "Hz")])
proc(VERB_, "Reverb", "A room.",
     [P("Size", .1, 4, 1, "x"), P("Decay", .05, 200, 1.5, "s", logs=True), P("Damping", 500, 20000, 6000, "Hz"), P("Before", 0, 300, 10, "ms"),
      P("Movement", 0, 100, 15), P("From", 20, 2000, 120, "Hz"), P("Width", 0, 200, 100), P("Wet", 0, 200, 25), P("Dry", 0, 100, 100),
      P("Early", 0, 100, 20), P("Diffusion", 0, 100, 100), P("Shimmer", 0, 100, 0), P("Cut after", 0, 1000, 0, "ms", off="never"),
      P("To", 1000, 20000, 14000, "Hz"), P("Duck", 0, 100, 0)])
proc(SPRING_, "Spring", "Springs.", [P("Decay", .1, 10, 1.6, "s"), P("Tension", 5, 200, 42, "ms"), P("Wet", 0, 100, 40), P("Tone", 500, 16000, 4200, "Hz")])
proc(REVERSE_, "Backwards", "Pieces played backwards.", [P("Piece", 50, 2000, 420, "ms"), P("Wet", 0, 200, 60), P("Back into it", 0, 100, 0)])
proc(DELAY_, "Echo", "Left and right apart.",
     [P("Left", 1, 2600, 350, "ms"), P("Right", 1, 2600, 350, "ms"), P("Again", 0, 100, 35), P("Across", 0, 100, 0), P("From", 20, 2000, 120, "Hz"),
      P("To", 500, 20000, 7000, "Hz"), P("Wet", 0, 200, 35), P("Wow", 0, 5, 0, "ms"), P("Warmth", 0, 100, 0), P("Duck", 0, 100, 0), P("Dry", 0, 100, 100)])
proc(TAPS_, "Taps", "One echo after the other.",
     [P("How many", 1, 16, 6, ""), P("Apart", 5, 500, 70, "ms"), P("Fall", 0, 100, 70), P("Spread", 0, 100, 100), P("To", 500, 20000, 7000, "Hz"), P("Wet", 0, 200, 40)])
proc(CHORUS_, "Chorus and flanger", "Voices a little apart in time.",
     [P("Voices", 1, 8, 3, ""), P("Speed", .01, 50, .6, "Hz", logs=True), P("Depth", 0, 20, 3, "ms"), P("Late by", .01, 50, 12, "ms", logs=True),
      P("Again", -100, 100, 0), P("Width", 0, 200, 100), P("Wet", 0, 100, 50), P("Dry", 0, 100, 100), P("Below this stays", 10, 1000, 120, "Hz", off="nothing")])
proc(PHASER_, "Phaser", "Notches that move.",
     [P("Stages", 2, 16, 6, ""), P("Speed", .01, 10, .3, "Hz", logs=True), P("Octaves", .1, 6, 1.2, "x"), P("Middle", 100, 5000, 900, "Hz"),
      P("Again", 0, 100, 40), P("Stereo", 0, 100, 50), P("Wet", 0, 100, 100)])
proc(TREM_, "Tremolo", "Level that moves.",
     [P("Speed", .01, 50, 4, "Hz", logs=True), P("Depth", 0, 100, 60), P("Shape", 0, 4, 0, "", ("Sine", "Triangle", "Square", "Drop", "At random")),
      P("Left and right apart", 0, 100, 0), P("Split at", 20, 2000, 20, "Hz", off="none"), P("Smooth", .5, 500, 2, "ms")])
proc(ROTARY_, "Rotating loudspeaker", "Horn and drum.", [P("Speed", 0, 100, 0), P("Depth", 0, 100, 80), P("Horn against drum", 0, 100, 10), P("Drive", 0, 100, 20), P("Mix", 0, 100, 100)])
proc(SHIFT_, "Frequency shifter", "Every frequency moved by so many Hz.",
     [P("By", 0, 5000, 30, "Hz"), P("Kind", 0, 2, 1, "", ("Ring", "Up", "Left up, right down")), P("Wet", 0, 100, 100), P("Slowly", 0, 10, 0, "Hz"), P("By how much", 0, 100, 0, "Hz")])
proc(FILTER_, "Moving filter", "A filter that moves, slowly or with the level.",
     [P("Kind", 0, 3, 0, "", ("Low pass", "High pass", "Band pass", "Notch")), P("Frequency", 20, 20000, 1000, "Hz"), P("Q", .1, 20, .8, "Q", logs=True),
      P("Slowly", 0, 10, 0, "Hz"), P("Octaves", 0, 6, 0, "x"), P("With the level", -8, 8, 0, "x"), P("Attack", .1, 500, 8, "ms"), P("Release", 5, 3000, 160, "ms"),
      P("Mix", 0, 100, 100), P("Steep", 0, 1, 0, "", ("12 dB/oct", "24 dB/oct"))])
proc(RESON_, "Resonator", "Strings that sound along.",
     [P("Note", 20, 2000, 110, "Hz"), P("Chord", 0, 5, 1, ""), P("How long", 50, 99.9, 94), P("Tone", 500, 16000, 4000, "Hz"), P("Wet", 0, 100, 40)])
proc(NOISE_, "Noise", "Noises of all kinds.",
     [P("Kind", 0, 11, 0, "", ("White", "Pink", "Brown", "Record", "Hum, 50 Hz", "Hum, 60 Hz", "Tape hiss", "Rain", "Wind", "Fire", "Sea", "Fan")),
      P("Level", -90, 0, -38, "dB"), P("Tone", 100, 20000, 14000, "Hz"), P("With the music", 0, 100, 0), P("Width", 0, 100, 100)])
proc(WOW_, "Wow and flutter", "Not quite the same speed.",
     [P("Wow", 0, 10, 1, "ms"), P("Wow speed", .05, 5, .6, "Hz"), P("Flutter", 0, 2, .08, "ms"), P("Flutter speed", 1, 40, 7, "Hz"),
      P("At random", 0, 300, 30), P("Once around", 0, 200, 0)])
proc(CLICK_, "Click remover", "Clicks taken out.", [P("Eagerness", 0, 100, 50), P("Longest", .05, 5, .6, "ms")])
proc(HUM_, "Hum remover", "Hum of the mains taken out.", [P("Mains", 40, 70, 50, "Hz"), P("Overtones", 1, 16, 6, "n"), P("Q", 1, 100, 18, "Q", logs=True), P("Mix", 0, 100, 100)])
proc(DENOISE_, "Hiss remover", "Hiss taken out.", [P("Less by", 0, 60, 12, "dB"), P("Threshold", 1, 20, 3, "x"), P("From", 20, 10000, 20, "Hz", off="all"), P("Smoothing", 0, 100, 60)])
proc(PITCH_, "Pitch", "Higher or lower.",
     [P("Left", -24, 24, 0, "st"), P("Right", -24, 24, 0, "st"), P("Piece", 10, 300, 60, "ms"), P("Wet", 0, 100, 100), P("Dry", 0, 100, 0), P("Late by", 0, 200, 0, "ms")])
proc(SPECTRAL_, "Spectral", "Frequencies by themselves.",
     [P("Kind", 0, 5, 0, "", ("Blur", "Robot", "Whisper", "Contrast", "Hold", "Only the strongest")), P("Amount", -100, 200, 60), P("Mix", 0, 100, 100)])
proc(CONV_, "Convolver", "A room or device from a recording of it.", [P("Wet", 0, 200, 50), P("Dry", 0, 100, 100), P("Late by", 0, 300, 0, "ms")], file=True)
proc(STUTTER_, "Stutter", "Pieces that come again.", [P("Piece", 20, 1000, 120, "ms"), P("Again", 1, 16, 3, ""), P("How likely", 0, 100, 30), P("Mix", 0, 100, 100)])
proc(CLOUD_, "Cloud", "Small pieces of the last seconds.",
     [P("Piece", 10, 500, 180, "ms"), P("How many", 1, 100, 14, "/s"), P("How far back", .05, 3, 1, "s"), P("Semitones", -24, 24, 0, "st"), P("Wet", 0, 200, 50)])

BY_KEY = {e.key: e for e in ALL + PROCS}
assert len(BY_KEY) == len(ALL) + len(PROCS), "two enhancements have the same name"
PROC_OF = {}    # a processor of the engine: the processor for engineers that stands for it
for _e in PROCS:
    for _k, _p in _e.rack(_e.defaults()):
        PROC_OF.setdefault(_k, _e)
PROC_OF[LPEQ_] = PROC_OF[EQ_]


def stem_gains(items) -> list[float] | None:
    """How loud each part plays (drums, bass, the rest, vocals; 1: as it is) with the Stems enhancements among `items` (those
    on), or None when they change nothing and the song plays as it is"""
    g = [1.0] * 4
    for x in items:
        parts = STEM_KEYS.get(x.key)
        if not parts:
            continue
        for s, v, which in zip(x.e.sliders, x.values, parts):
            k = 0.0 if s.is_off(v) else 10 ** (max(s.low, min(s.high, v)) / 20)
            for i in which:
                g[i] *= k
    return None if all(abs(v - 1) < 1e-4 for v in g) else g


def find(key: str) -> Enhancement | None:
    """by its key; a processor there more than once has "~2", "~3"... after its own"""
    return BY_KEY.get(str(key).split("~")[0])


def title_of(key: str) -> str:
    """Its name, and which one it is if it's there more than once: "Compressor 2"."""
    e = find(key)
    if e is None:
        return key
    n = str(key).partition("~")[2]
    return f"{e.name} {n}" if n else e.name


def setting_text(s: Slider, v: float) -> str:
    """"ratio 4.00:1"; "Q 1.00", not "q Q 1.00"."""
    text = s.text(v)
    return text if text.lower().startswith(s.name.lower()) else f"{s.name.lower()} {text}"


def summary(key: str, values: list[float]) -> str:
    """A few words on how it's set."""
    e = find(key)
    if e is None:
        return ""
    if e.view == "eq":
        n, (gain, phase, length) = len(bands_of(values)), values[LPB * 5:LPB * 5 + 3]
        bits = [f"{n} band{'s' if n != 1 else ''}" if n else "no bands", "linear phase, " + ("short", "middle", "long")[int(round(length))] if phase >= .5 else "natural phase"]
        if gain:
            bits.append(f"output {gain:+.1f} dB")
    else:
        shown = [(sl, v) for sl, v in zip(e.sliders, values) if sl.name != "Where"][:3]
        bits = [setting_text(sl, v) for sl, v in shown]
    if e.pro and values and int(round(values[-1])):
        bits.append(WHERE_NAMES[int(round(values[-1]))].lower())
    return ", ".join(bits)


def processors_of(kind: int, p: list[float], file: str = "") -> list[dict]:
    """What a processor with these settings is in the engineer's view: as many as it takes (an equalizer may need two)."""
    e = PROC_OF.get(kind)
    if e is None:
        return []
    p = (list(p) + [0.0] * (WHERE + 1))[:WHERE + 1]
    if kind == EQ_:
        secs = [(int(p[2 + i * 4]), *p[3 + i * 4:6 + i * 4]) for i in range(EQN)]
        secs = [b for b in secs if b[0] in EQ_CODES and b[0] >= 0 and b[3] > 0 and (b[2] != 0 or b[0] in (LP, HP, BP, NOTCH, ALLPASS))]
        where = p[0] if 0 < p[0] <= 4 else p[WHERE]
        out = []
        for i in range(0, max(1, len(secs)), LPB):
            v = e.defaults()
            for b in range(LPB):
                v[b * 5] = 0
            for b, (code, f, g, q) in enumerate(secs[i:i + LPB]):
                v[b * 5:b * 5 + 5] = [EQ_CODES.index(code), f, g, q, 0]
            v[LPB * 5] = p[1] if i == 0 else 0
            v[-1] = where
            out.append({"key": e.key, "values": v, "on": True})
        return out
    v = []
    for s, x in zip(e.sliders[:-1], p):
        if s.off and x == 0:
            v.append(s.high if s.off_high else s.low)
        else:
            v.append(x * 100 if s.unit == "%" else x)
    v.append(p[WHERE])
    d = {"key": e.key, "values": v, "on": True}
    if file:
        d["file"] = file
    return [d]

# ---------------------------------------------------------------------- ready-made sets
SETS: tuple = (
    ("Everyday", (("clarity", 35), ("bass-boost", 3, 100), ("wide-highs", 30), ("even-level", 40))),
    ("Late at night", (("night", 60), ("small-hours", 40))),
    ("Evening record", (("vinyl", 45), ("tube", 30), ("wooden-room", 15, 100))),
    ("Cassette in the car", (("cassette", 55), ("car-radio-1970", 30))),
    ("Concert", (("concert-hall", 30, 100), ("wider", 35), ("punch", 25))),
    ("First row", (("presence", 2.5), ("punch", 40), ("small-room", 20, 100))),
    ("Last row", (("large-hall", 45, 100), ("treble-cut", 3, 6000))),
    ("Cinema", (("dialogue-and-effects", 45), ("deep-bass", 4), ("three-dimensional", 40))),
    ("Gym", (("punch", 50), ("club-bass", 50), ("multiband-compressor", 50))),
    ("Focus", (("small-hours", 50), ("narrower", 30), ("brown-noise", 25))),
    ("Falling asleep", (("dark", 50), ("small-hours", 60), ("soft-rain", 40))),
    ("By the fire", (("warm", 45), ("triode", 40), ("fireplace", 45))),
    ("Rainy window", (("velvet", 50), ("rain", 45), ("studio", 20, 100))),
    ("Laptop", (("laptop", 65), ("out-of-the-laptop", 45))),
    ("Small earphones", (("earbud-correction", 60), ("gentle-crossfeed", 50))),
    ("Large headphones", (("loudspeakers-in-a-room", 60), ("open-back-bass", 40))),
    ("Old mono songs", (("stereo-out-of-mono", 55), ("clicks-out", 45), ("hiss-out", 8))),
    ("Old tapes", (("old-highs-back", 45), ("hum-out-50-hz", 5), ("noise-out", 8))),
    ("Small MP3 files", (("bring-back-highs", 45), ("low-bit-rate", 40))),
    ("Podcast", (("podcast", 60), ("clear-voice", 30))),
    ("Sing along", (("karaoke", 100), ("plate", 20, 100))),
    ("Guitars", (("rock", 45), ("tube-push-pull", 30), ("glue", 40))),
    ("Strings", (("classical", 45), ("concert-hall", 20, 100), ("air", 2))),
    ("Choir", (("church", 25, 100), ("choir-around", 25))),
    ("Dance floor", (("club-bass", 60), ("pumping", 30, 2.1), ("club", 25, 100))),
    ("Dub plate", (("dub", 40, 100, 70), ("deep-bass", 6), ("filter-sweep", 40, .08))),
    ("Shoegaze", (("wide-chorus", 45, .4), ("shimmer", 40, 100), ("overdrive", 20))),
    ("Slowed", (("slow-and-wide", 60),)),
    ("Sped up", (("quick-and-bright", 60),)),
    ("Dreaming", (("dream", 55), ("soft-rain", 20))),
    ("Deep sea", (("under-water", 80), ("sea-at-a-distance", 35))),
    ("Party next door", (("behind-a-door", 100), ("from-upstairs", 40))),
    ("Around you", (("around-the-head", 85), ("small-room", 25, 100))),
    ("Station at night", (("medium-wave", 65), ("tape-hiss", 20))),
    ("1925", (("gramophone", 70),)),
    ("1955", (("shellac", 35), ("tube-radio-balance", 60))),
    ("1985", (("cassette", 45), ("gated", 20, 100), ("chorus", 25, .6))),
    ("8-bit", (("eight-bits", 80), ("mono", 100))),
    ("Loud", (("maximizer", 55), ("smile", 35))),
    ("Clean", (("clarity", 45), ("de-mud", 45), ("air", 3), ("focus", 35))),
)


def set_values(entry) -> dict:
    e = BY_KEY[entry[0]]
    v = e.defaults()
    for i, x in enumerate(entry[1:]):
        v[i] = float(x)
    return {"key": e.key, "values": v, "on": True}


for _n, _items in SETS:
    for _i in _items:
        assert _i[0] in BY_KEY and len(_i) - 1 <= len(BY_KEY[_i[0]].sliders), (_n, _i)


# ---------------------------------------------------------------------- what's on
@dataclass
class Item:
    key: str
    values: list[float]
    on: bool = True
    file: str = ""
    id: int = field(default=0, compare=False)
    delta: bool = field(default=False, compare=False)     # only what it changes is heard; not kept

    @property
    def e(self) -> Enhancement:
        return find(self.key)

    def data(self) -> dict:
        d = {"key": self.key, "values": [round(v, 4) for v in self.values], "on": self.on}
        if self.file:
            d["file"] = self.file
        return d


def clean(data) -> Item | None:
    """Out of settings or a file: only what's possible."""
    if not isinstance(data, dict) or not isinstance(data.get("key"), str) or find(data["key"]) is None:
        return None
    e = find(data["key"])
    key = data["key"]
    if key != e.key and not (e.pro and re.fullmatch(r"~[0-9]{1,4}", key[len(e.key):])):
        return None
    v = e.defaults()
    got = data.get("values")
    for i, s in enumerate(e.sliders):
        try:
            x = float(got[i])
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        if x == x:
            v[i] = max(s.low, min(s.high, x))
    f = data.get("file", "")
    return Item(key, v, data.get("on", True) is not False, str(f)[:1000] if e.file and isinstance(f, str) else "")


def read_list(text) -> list[Item]:
    try:
        data = json.loads(text) if isinstance(text, str) else text
    except (ValueError, RecursionError):
        return []
    return [x for x in (clean(d) for d in (data if isinstance(data, list) else [])[:MOST]) if x is not None]


class Enhancements(QObject):
    """What's on, in its order. `engine()` gives the sound engine, or None."""
    changed = Signal()           # which ones there are, or whether they're on
    tuned = Signal(str)          # only a setting of this one

    def __init__(self, qs, engine, parent=None):
        super().__init__(parent)
        self.qs, self._engine = qs, engine
        self._next = 1
        self._back: list[str] = []       # how it was, for undoing
        self._ahead: list[str] = []      # what was undone, for doing again
        self._last = (None, 0.0)
        self.items: list[Item] = []
        self.on = bool(qs.value("music/fx_on", True, type=bool))
        self.match = bool(qs.value("music/fx_match", True, type=bool))
        self.bypass = False          # held down: how it was without
        self.favourites: set[str] = {k for k in str(qs.value("music/fx_fav", "") or "").split(",") if k in BY_KEY}
        self.own: dict[str, list[Item]] = {}
        try:
            for name, items in json.loads(str(qs.value("music/fx_sets", "") or "{}")).items():
                got = read_list(items)
                if got:
                    self.own[str(name)[:60]] = got
        except (ValueError, AttributeError, RecursionError):
            pass
        self._put(read_list(str(qs.value("music/fx", "") or "[]")))
        # Remaster's processors for the song playing, by strength (0..1): set by the music page as songs change
        self.remaster = lambda strength: []
        self.applied = lambda: None      # called after each change goes to the engine (the music page sees to stems)
        if not qs.value("music/remaster_added", False, type=bool):
            # on by default: once, also where enhancements were chosen before it was there
            qs.setValue("music/remaster_added", True)
            if self.get(REMASTER) is None and len(self.items) < MOST:
                x = Item(REMASTER, BY_KEY[REMASTER].defaults())
                x.id = self._next * 10
                self._next += 1
                self.items.insert(0, x)
                self._save()

    def _put(self, items: list[Item]):
        self.items = []
        for x in items[:MOST]:
            x.id = self._next * 10
            self._next += 1
            self.items.append(x)

    # ---- asking
    def get(self, key: str) -> Item | None:
        return next((x for x in self.items if x.key == key), None)

    def active(self) -> list[Item]:
        return [x for x in self.items if x.on] if self.on and not self.bypass else []

    def leveled(self) -> bool:
        """Whether one of them is meant to change how loud it is."""
        return any(x.e.level for x in self.active())

    def parts(self, x: Item) -> list[tuple[int, int, list[float]]]:
        """What one of them is in the engine: (id, processor, settings)."""
        try:
            parts = self.remaster(x.values[0] / 100) if x.key == REMASTER else x.e.rack(x.values)
        except (ArithmeticError, ValueError, IndexError):
            return []
        out = []
        for i, (kind, p) in enumerate(parts):
            if x.delta and len(parts) == 1:
                p = (list(p) + [0.0] * (DELTA + 1))[:max(len(p), DELTA + 1)]
                p[DELTA] = 1.0
            out.append((x.id + i, kind, p))
        return out

    def rack(self) -> list[tuple[int, int, list[float]]]:
        return [p for x in self.active() for p in self.parts(x)][:32]

    def rack_with(self, remaster) -> list[tuple[int, int, list[float]]]:
        """The same with Remaster's processors for another song (one being exported)"""
        keep = self.remaster
        self.remaster = remaster
        try:
            return self.rack()
        finally:
            self.remaster = keep

    # ---- undoing
    def _mark(self, what=None):
        """Called before a change: how it is now can be gone back to. Changes of one setting close together are one."""
        now = time.monotonic()
        if what is not None and self._last[0] == what and now - self._last[1] < 1.5:
            self._last = (what, now)
            return
        self._last = (what, now)
        self._back.append(self._state())
        del self._back[:-200]
        self._ahead.clear()

    def _state(self) -> str:
        return json.dumps({"on": self.on, "items": [x.data() for x in self.items]})

    def _restore(self, state: str):
        try:
            d = json.loads(state)
        except ValueError:
            return
        ids = {x.key: x.id for x in self.items}
        items = [x for x in (clean(i) for i in d.get("items", [])) if x is not None][:MOST]
        for x in items:
            if x.key in ids:
                x.id = ids[x.key]
            else:
                x.id = self._next * 10
                self._next += 1
            old = self.get(x.key)
            x.delta = bool(old and old.delta)
        self.items = items
        self.on = bool(d.get("on", True))
        self.qs.setValue("music/fx_on", self.on)
        self._last = (None, 0.0)
        self._done()

    def can_undo(self) -> bool:
        return bool(self._back)

    def can_redo(self) -> bool:
        return bool(self._ahead)

    def undo(self) -> bool:
        if not self._back:
            return False
        self._ahead.append(self._state())
        self._restore(self._back.pop())
        return True

    def redo(self) -> bool:
        if not self._ahead:
            return False
        self._back.append(self._state())
        self._restore(self._ahead.pop())
        return True

    # ---- changing
    def _save(self):
        self.qs.setValue("music/fx", json.dumps([x.data() for x in self.items], ensure_ascii=False))

    def apply(self):
        e = self._engine()
        if e is not None:
            e.fx(self.rack(), self.match and not self.leveled())
        self.applied()

    def _done(self):
        self._save()
        self.apply()
        self.changed.emit()

    def add(self, key: str, another: bool = False, at: int = -1, values: list[float] | None = None) -> Item | None:
        """`another`: a processor that's there already comes again, as key~2 and so on; `at`: where in the list."""
        e = find(key)
        if e is None:
            return None
        x = self.get(key)
        if x is not None and another and e.pro:
            n = 2
            while self.get(f"{e.key}~{n}") is not None:
                n += 1
            key, x = f"{e.key}~{n}", None
        if x is None:
            if len(self.items) >= MOST:
                return None
            self._mark()
            x = Item(key, list(values) if values is not None else e.defaults())
            x.id = self._next * 10
            self._next += 1
            self.items.insert(at if 0 <= at <= len(self.items) else len(self.items), x)
        else:
            self._mark()
        x.on = True
        self._done()
        return x

    def remove(self, key: str):
        if self.get(key) is not None:
            self._mark()
        self.items = [x for x in self.items if x.key != key]
        self._done()

    def can_delta(self, key: str) -> bool:
        """Whether only what it changes can be heard: when it's one processor alone."""
        x = self.get(key)
        try:
            return x is not None and len(x.e.rack(x.values)) == 1
        except (ArithmeticError, ValueError):
            return False

    def set_delta(self, key: str, on: bool):
        """Only what it changes is heard (not undone, not kept)."""
        x = self.get(key)
        if x is not None and x.delta != on:
            x.delta = on
            self.apply()
            self.changed.emit()

    def unpack(self, key: str) -> list[str]:
        """An enhancement taken apart into the processors it's made of, with the same settings, where it was. Their keys."""
        x = self.get(key)
        if x is None or x.e.pro:
            return []
        try:
            parts = x.e.rack(x.values)
        except (ArithmeticError, ValueError):
            return []
        made = [d for kind, p in parts for d in processors_of(kind, p, x.file)]
        if not made or len(self.items) - 1 + len(made) > MOST:
            return []
        self._mark()
        at = self.items.index(x)
        self.items.remove(x)
        keys = []
        for d in made:
            e = find(d["key"])
            k, n = e.key, 2
            while self.get(k) is not None or k in keys:
                k, n = f"{e.key}~{n}", n + 1
            d["key"] = k
            y = clean(d)
            y.on = x.on
            y.id = self._next * 10
            self._next += 1
            self.items.insert(at, y)
            at += 1
            keys.append(k)
        self._done()
        return keys

    def chain_text(self) -> str:
        """What's in use, as a file: a chain another Lyrelight can read."""
        return json.dumps({"lyrelight chain": 1, "items": [x.data() for x in self.items]}, ensure_ascii=False, indent=1)

    def use_chain_text(self, text: str) -> bool:
        try:
            d = json.loads(text)
        except (ValueError, RecursionError):
            return False
        items = read_list(d.get("items") if isinstance(d, dict) else d)
        if not items:
            return False
        self._mark()
        self._put(items)
        self._done()
        return True

    def toggle(self, key: str) -> bool:
        x = self.get(key)
        if x is not None and x.on:
            self.remove(key)
            return False
        return self.add(key) is not None

    def set_on(self, key: str, on: bool):
        x = self.get(key)
        if x is not None and x.on != on:
            self._mark()
            x.on = on
            self._done()

    def set_value(self, key: str, i: int, v: float):
        x = self.get(key)
        if x is not None and 0 <= i < len(x.values):
            s = x.e.sliders[i]
            v = max(s.low, min(s.high, v))
            if v == x.values[i]:
                return
            self._mark((key, i))
            x.values[i] = v
            self._save()
            self.apply()
            self.tuned.emit(key)

    def set_values(self, key: str, values: dict[int, float]):
        """Several of one's settings at once (a point of a curve that's dragged)."""
        x = self.get(key)
        if x is None:
            return
        new = list(x.values)
        for i, v in values.items():
            if 0 <= i < len(new):
                s = x.e.sliders[i]
                new[i] = max(s.low, min(s.high, v))
        if new != x.values:
            self._mark((key, tuple(sorted(values))))
            x.values = new
            self._save()
            self.apply()
            self.tuned.emit(key)

    def reset(self, key: str):
        x = self.get(key)
        if x is not None:
            self._mark()
            x.values = x.e.defaults()
            self._done()

    def set_file(self, key: str, path: str):
        x = self.get(key)
        if x is not None:
            self._mark()
            x.file = path
            self._done()

    def move(self, key: str, by: int):
        i = next((k for k, x in enumerate(self.items) if x.key == key), -1)
        j = i + by
        if i >= 0 and 0 <= j < len(self.items):
            self._mark()
            self.items[i], self.items[j] = self.items[j], self.items[i]
            self._done()

    def clear(self):
        if self.items:
            self._mark()
        self.items = []
        self._done()

    def set_all(self, on: bool):
        self._mark()
        self.on = on
        self.qs.setValue("music/fx_on", on)
        self._done()

    def set_match(self, on: bool):
        self.match = on
        self.qs.setValue("music/fx_match", on)
        self._done()

    def set_bypass(self, on: bool):
        if on != self.bypass:
            self.bypass = on
            self.apply()
            self.changed.emit()

    def favourite(self, key: str, on: bool):
        (self.favourites.add if on else self.favourites.discard)(key)
        self.qs.setValue("music/fx_fav", ",".join(sorted(self.favourites)))
        self.changed.emit()

    # ---- sets
    def use_set(self, name: str):
        got = self.own.get(name)
        if got is not None:
            items = [clean(x.data()) for x in got]
        else:
            items = [clean(set_values(x)) for n, s in SETS if n == name for x in s]
        if items:
            self._mark()
            self._put([x for x in items if x is not None])
            if not self.on:
                self.on = True
                self.qs.setValue("music/fx_on", True)
            self._done()

    def save_set(self, name: str):
        name = " ".join(name.split())[:60]
        if name and self.items:
            self.own[name] = [x for x in (clean(i.data()) for i in self.items) if x is not None]
            self._save_sets()

    def delete_set(self, name: str):
        self.own.pop(name, None)
        self._save_sets()

    def _save_sets(self):
        self.qs.setValue("music/fx_sets", json.dumps({n: [x.data() for x in i] for n, i in self.own.items()}, ensure_ascii=False))
        self.changed.emit()

    def set_name(self) -> str:
        """The set that's on, if what's on is exactly one."""
        now = [(x.key, [round(v, 3) for v in x.values]) for x in self.items if x.on]
        if not now:
            return ""
        for n, s in SETS:
            if len(s) == len(now) and [(d["key"], [round(v, 3) for v in d["values"]]) for d in map(set_values, s)] == now:
                return n
        return next((n for n, s in self.own.items() if [(x.key, [round(v, 3) for v in x.values]) for x in s if x.on] == now), "")
