"""Writes egplayer/eqpresets.py: the equalizer's presets.

Three kinds, marked in the player:
  standard  computed here from a published curve, by fitting the equalizer's ten bands to it
  measured  headphones: AutoEq's ten-band settings (tools/eq/headphones.json, MIT licence, tools/licenses/AutoEq-MIT.txt)
  practice  set by hand after common mixing and repair practice

Usage: .venv\\Scripts\\python.exe tools\\make_eq_presets.py
"""
import json
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from egplayer.equalizer import MOST, response  # noqa: E402

# ------------------------------------------------------------------------------------------- fitting
GRID = [28 * (17000 / 28) ** (i / 71) for i in range(72)]


def solve(a, b):
    n = len(b)
    m = [row[:] + [x] for row, x in zip(a, b)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        m[c], m[p] = m[p], m[c]
        for r in range(n):
            if r != c and m[r][c]:
                k = m[r][c] / m[c][c]
                m[r] = [x - k * y for x, y in zip(m[r], m[c])]
    return [m[i][n] / m[i][i] for i in range(n)]


def fit(curve, anchor=False, low=28.0, high=17000.0):
    """Ten gains whose sum comes closest to curve(f) in dB. The level doesn't matter (it's turned down anyway), so the
    curve may move up or down as a whole, unless it's anchored. Returns gains, and the largest error in dB."""
    grid = [f for f in GRID if low <= f <= high]
    want = [curve(f) for f in grid]
    g, off = [0.0] * 10, 0.0
    for _ in range(40):
        now = response(g, grid)
        err = [w - n - off for w, n in zip(want, now)]
        cols = []
        for k in range(10):
            up = g[:]
            up[k] += 0.25
            cols.append([(a - b) / 0.25 for a, b in zip(response(up, grid), now)])
        if not anchor:
            cols.append([1.0] * len(grid))
        n = len(cols)
        ata = [[sum(x * y for x, y in zip(cols[i], cols[j])) + ((0.02 if i < 10 else 1e-6) if i == j else 0) for j in range(n)] for i in range(n)]
        atb = [sum(x * e for x, e in zip(cols[i], err)) - (0.02 * g[i] if i < 10 else 0) for i in range(n)]
        d = solve(ata, atb)
        g = [max(-MOST, min(MOST, x + 0.8 * y)) for x, y in zip(g, d)]
        if not anchor:
            off += 0.8 * d[10]
    g = [round(x, 1) for x in g]
    now = response(g, grid)
    if not anchor:
        off = sum(w - n for w, n in zip(want, now)) / len(grid)
    return g, max(abs(w - n - off) for w, n in zip(want, now))


def table(points):
    xs = sorted(points)

    def at(f):
        if f <= xs[0]:
            return points[xs[0]]
        if f >= xs[-1]:
            return points[xs[-1]]
        k = next(i for i, x in enumerate(xs) if x >= f)
        a, b = xs[k - 1], xs[k]
        return points[a] + (points[b] - points[a]) * math.log(f / a) / math.log(b / a)
    return at


# ------------------------------------------------------------------------------------------- published curves
_F = [20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000,
      6300, 8000, 10000, 12500]
_A = [.532, .506, .480, .455, .432, .409, .387, .367, .349, .330, .315, .301, .288, .276, .267, .259, .253, .250, .246, .244, .243, .243,
      .243, .242, .242, .245, .254, .271, .301]
_L = [-31.6, -27.2, -23.0, -19.1, -15.9, -13.0, -10.3, -8.1, -6.2, -4.5, -3.1, -2.0, -1.1, -.4, 0, .3, .5, 0, -2.7, -4.1, -1.0, 1.7,
      2.5, 1.2, -2.1, -7.1, -11.2, -10.7, -3.1]
_T = [78.5, 68.7, 59.5, 51.1, 44.0, 37.5, 31.5, 26.5, 22.1, 17.9, 14.4, 11.4, 8.6, 6.2, 4.4, 3.0, 2.2, 2.4, 3.5, 1.7, -1.3, -4.2, -6.0,
      -5.4, -1.5, 6.0, 12.6, 13.9, 12.3]


def iso226(phon):
    """Equal loudness contour (ISO 226:2003), dB SPL by frequency."""
    out = {}
    for f, a, u, t in zip(_F, _A, _L, _T):
        af = 4.47e-3 * (10 ** (0.025 * phon) - 1.15) + (0.4 * 10 ** ((t + u) / 10 - 9)) ** a
        out[f] = 10 / a * math.log10(af) - u + 94
    return table(out)


def quieter(heard, mixed=80):
    a, b = iso226(heard), iso226(mixed)
    return lambda f: (a(f) - heard) - (b(f) - mixed)


X_CURVE = table({40: -1, 50: 0, 2000: 0, 2500: -1, 3150: -2, 4000: -3, 5000: -4, 6300: -5, 8000: -6, 10000: -7, 12500: -9, 16000: -11})
OLD_FILM = table({40: -8, 63: -3, 125: 0, 1000: 0, 2000: -1, 2500: -3, 3150: -5, 4000: -7.5, 5000: -10.5, 6300: -14, 8000: -18, 10000: -23})
HARMAN = table({25: 8.1, 31: 8.1, 62: 6.9, 90: 5.6, 125: 3.6, 180: 1.8, 250: 1.3, 500: 1.0, 1000: 0, 2000: -.8, 3000: -2.6, 4000: -1.3,
                6000: -1.5, 8000: -1.4, 12000: -1.7, 16000: -1.0})


def db(x):
    return 20 * math.log10(x)


def tau(f, us):
    return math.hypot(1, 2 * math.pi * f * us * 1e-6)


def phono(turnover, corner=None, shelf=None):
    """A record's playback curve: bass turnover, treble corner and bass shelf in Hz."""
    def at(f):
        bass = db(math.hypot(1, turnover / f)) - (db(math.hypot(1, shelf / f)) if shelf else 0)
        return bass - (db(math.hypot(1, f / corner)) if corner else 0)
    return at


RIAA = phono(500.5, 2122.1, 50.05)  # 318, 75 and 3180 µs


def after_riaa(turnover, corner=None, shelf=None):
    right = phono(turnover, corner, shelf)
    return lambda f: right(f) - RIAA(f)


def nal_r(levels):
    """Insertion gains (Byrne & Dillon 1986) for hearing levels at 250, 500, 1000, 2000, 4000, 6000 Hz."""
    x = 0.05 * (levels[1] + levels[2] + levels[3])
    gains = [x + 0.31 * h + k for h, k in zip(levels, (-17, -8, 1, -1, -2, -2))]
    return table(dict(zip((250, 500, 1000, 2000, 4000, 6000), (max(0.0, g) for g in gains))))


def speech(strength):
    """Lifts what carries words, by the octave weights of the Speech Intelligibility Index (ANSI S3.5)."""
    w = {250: .0617, 500: .1671, 1000: .2373, 2000: .2648, 4000: .2142, 8000: .0549}
    lift = {f: strength * (x - .0549) / (.2648 - .0549) for f, x in w.items()}
    return table({31: -1.6 * strength, 62: -1.2 * strength, 125: -.7 * strength, **lift, 16000: -.2 * strength})


STANDARD = [
    ("Basics", "Listeners' favourite", HARMAN, True, "What most listeners preferred in Harman's studies: more deep bass, a little less treble."),
    ("Basics", "Darker tilt", lambda f: -1.0 * math.log2(f / 700), False, "1 dB less per octave upwards."),
    ("Basics", "Slightly darker tilt", lambda f: -.5 * math.log2(f / 700), False, "½ dB less per octave upwards."),
    ("Basics", "Brighter tilt", lambda f: 1.0 * math.log2(f / 700), False, "1 dB more per octave upwards."),
    ("Basics", "Slightly brighter tilt", lambda f: .5 * math.log2(f / 700), False, "½ dB more per octave upwards."),
    ("Rest", "White noise to pink", lambda f: -3.01 * math.log2(f / 700), False, "3 dB less per octave, as pink noise has."),
    ("Quiet listening", "A bit quieter than mixed", quieter(70), False, "The ear loses bass first when it's quiet (ISO 226): 80 phon heard at 70."),
    ("Quiet listening", "Evening volume", quieter(60), False, "ISO 226: 80 phon heard at 60. Bass and treble come back at low volume."),
    ("Quiet listening", "Night volume", quieter(50), False, "ISO 226: 80 phon heard at 50."),
    ("Quiet listening", "Barely audible", quieter(40), False, "ISO 226: 80 phon heard at 40. For very low volume only."),
    ("Quiet listening", "Evening volume, film", quieter(60, 85), False, "Films are mixed louder than music (85 dB). ISO 226: heard at 60 phon."),
    ("Quiet listening", "Night volume, film", quieter(50, 85), False, "Films are mixed at 85 dB. ISO 226: heard at 50 phon."),
    ("Quiet listening", "Louder than mixed", quieter(88, 80), False, "ISO 226 the other way round: takes back bass at high volume."),
    ("Speech", "Clearer speech", speech(3.5), False, "Lifts what carries words, by the weights of the Speech Intelligibility Index (ANSI S3.5)."),
    ("Speech", "Clearest speech", speech(6.5), False, "The same, strongly (ANSI S3.5)."),
    ("Film and TV", "Cinema mix at home", lambda f: X_CURVE(f) * .55, False, "Cinemas play with less treble (X-curve, SMPTE ST 202), so cinema mixes sound sharp at home. About half of it, as usual for living rooms."),
    ("Film and TV", "Cinema mix, full X-curve", X_CURVE, False, "The whole X-curve of cinemas (SMPTE ST 202, ISO 2969). For mixes that are much too bright."),
    ("Film and TV", "Old film (before 1980)", lambda f: OLD_FILM(f) * .65, False, "Early film sound was made for cinemas with very little treble (Academy curve, SMPTE ST 214; about two thirds of it). Takes away hiss and shrillness."),
    ("Film and TV", "Old film, gently", lambda f: OLD_FILM(f) * .35, False, "A third of the Academy curve: keeps more of the sparkle."),
    ("Old media", "CD with pre-emphasis", lambda f: -db(tau(f, 50)) + db(tau(f, 15)), False, "Some early CDs were copied without undoing their treble lift (50/15 µs, IEC 60908). This undoes it."),
    ("Old media", "Cassette: type I played as chrome", lambda f: db(tau(f, 120)) - db(tau(f, 70)), False, "Recorded with 120 µs, played with 70 µs: too dull. Corrected."),
    ("Old media", "Cassette: chrome played as type I", lambda f: db(tau(f, 70)) - db(tau(f, 120)), False, "Recorded with 70 µs, played with 120 µs: too bright. Corrected."),
    ("Old media", "FM radio, American on a European set", lambda f: db(tau(f, 50)) - db(tau(f, 75)), False, "Sent with 75 µs, received with 50 µs: too bright. Corrected."),
    ("Old media", "FM radio, European on an American set", lambda f: db(tau(f, 75)) - db(tau(f, 50)), False, "Sent with 50 µs, received with 75 µs: too dull. Corrected."),
    ("Old media", "LP before 1955: AES", after_riaa(400, 2500), False, "Digitised with the RIAA curve, made with the AES one (400 Hz, −12 dB)."),
    ("Old media", "LP before 1955: Columbia", after_riaa(500, 1590, 100), False, "Digitised with the RIAA curve, made with Columbia's (500 Hz, −16 dB, shelf at 100 Hz)."),
    ("Old media", "LP before 1955: NAB", after_riaa(500, 1590), False, "Digitised with the RIAA curve, made with the NAB one (500 Hz, −16 dB)."),
    ("Old media", "LP before 1955: RCA Orthophonic", after_riaa(500, 2500), False, "Digitised with the RIAA curve, made with RCA's old one (500 Hz, −12 dB)."),
    ("Old media", "Shellac 78: American", after_riaa(500, None, 50), False, "Digitised with the RIAA curve; 78s had no treble lift (500 Hz, flat). Right up to 8 kHz; they have little above."),
    ("Old media", "Shellac 78: European", after_riaa(250, None, 50), False, "Digitised with the RIAA curve; European 78s turned over at 250 Hz, without treble lift. Right up to 8 kHz."),
    ("Old media", "Shellac 78: Decca ffrr", after_riaa(250, 6366, 40), False, "Digitised with the RIAA curve; Decca's 78s: 250 Hz, −5 dB at 10 kHz."),
    ("Hearing", "Mild loss of high tones", nal_r([10, 15, 19, 25, 31, 35]), False, "Gains by the NAL-R formula (Byrne & Dillon) for a mild loss. Not a hearing aid, and no advice."),
    ("Hearing", "Moderate loss", nal_r([20, 20, 25, 35, 45, 50]), False, "Gains by the NAL-R formula for a moderate loss. Not a hearing aid, and no advice."),
    ("Hearing", "Stronger loss", nal_r([19, 28, 40, 52, 58, 58]), False, "Gains by the NAL-R formula for a moderate to severe loss. Not a hearing aid, and no advice."),
    ("Hearing", "High tones only, steep", nal_r([10, 10, 10, 15, 55, 70]), False, "Gains by the NAL-R formula for a loss above 3 kHz (standard audiogram S1). Not a hearing aid, and no advice."),
]

# ------------------------------------------------------------------------------------------- by practice
#  name | 31 62 125 250 500 1k 2k 4k 8k 16k | what it's for
PRACTICE = {
"Basics": """
Bass|6 5 3.5 1.5 0 0 0 0 0 0|More low end.
Bass, strong|9 7.5 5 2 0 0 0 0 0 0|A lot more low end.
Deep bass only|7 4 1 0 0 0 0 0 0 0|Rumble and weight, without boom.
Punch|0 2 4 2 0 0 0 0 0 0|The bass you feel: drums and impacts.
Less bass|-6 -5 -3 -1 0 0 0 0 0 0|Less boom.
Much less bass|-12 -9 -6 -2.5 0 0 0 0 0 0|For thin walls.
Treble|0 0 0 0 0 0 1 3 5 5.5|Crisper.
Treble, strong|0 0 0 0 0 0.5 2.5 5.5 8 8|Much crisper.
Air|0 0 0 0 0 0 0 0 2 5|Only the very top.
Less treble|0 0 0 0 0 0 -1 -3 -5 -6|Softer.
Much less treble|0 0 0 0 0 -1 -3 -6 -9 -11|Much softer.
Warm|2 2.5 2 1 0 0 -1 -2 -2.5 -3|Fuller and softer.
Bright|-2 -1.5 -1 -0.5 0 0 1 2 2.5 3|Lighter and clearer.
V shape|5 4 2 -1 -2 -2 -1 1.5 4 5|Bass and treble up, middle down.
Gentle V|2.5 2 1 0 -1 -1 -0.5 1 2 2.5|The same, less.
Middle forward|-3 -2 -1 1 2.5 3 2.5 1 -1 -2|Voices and instruments come closer.
Middle back|2 1.5 0.5 -1 -2.5 -3 -2 0 1.5 2|Wider and more distant.
Presence|0 0 0 -0.5 0 0.5 2 3 1.5 0|Brings the sound forward.
Smooth|1 1 0.5 0 0 -0.5 -1.5 -2.5 -1.5 -0.5|Takes off hardness.
""",
"Speech": """
Dialogue|-4 -3 -2 -2 0 1 3 3.5 1.5 0|Voices above music and effects.
Mumbling and whispering|-6 -5 -4 -3 -1 1.5 4 5.5 3 0|Brings out consonants.
Deep voice, boomy|-4 -4 -4.5 -3 -1 0 1 2 1 0|Less chest, more words.
Thin voice|0 1 3 3 1.5 0 -0.5 -1 -0.5 0|More body.
High or sharp voices|0 0.5 1 1 0.5 0 -2 -3.5 -2 -1|Softer, for long listening.
Children's voices|0 0 0.5 1 0.5 0 -1.5 -3 -2.5 -1|Less piercing.
Nasal voice|0 0 0 0 -1.5 -4 -2.5 0.5 0.5 0|Less honk.
Sharp S sounds|0 0 0 0 0 0 0 -1.5 -6 -3|Less hissing.
Strong accent or foreign language|-5 -4 -3 -1.5 0 2 4 4.5 2.5 0|Word endings stand out.
Podcast|-6 -2 1 -1 -0.5 0.5 2 2.5 1 -1|Full, close, clear.
Podcast, badly recorded|-9 -5 -2 -3 -1.5 1 3 3 0 -4|Less room and noise.
Audiobook|-6 -2 1 0.5 0 0 1 1 -0.5 -2|Warm, easy for hours.
Audiobook to fall asleep|-8 -3 1 1 0 -0.5 -1 -2.5 -5 -7|Soft, no sharp consonants.
News|-6 -3 -1 -1 0 1 2 2.5 1 0|Clear and neutral.
Interview|-6 -4 -2 -1.5 0 1 2 2 0.5 -1|Evens out different microphones.
Lecture|-6 -5 -3 -2 -1 0.5 2.5 3 1.5 0|Less room, more words.
Online course|-8 -5 -2 -1 0 1 2 2 0.5 -2|For headset microphones.
Language learning|-8 -6 -4 -2 0 1.5 3.5 4.5 3 0.5|Every consonant.
Sermon in a church|-4 -4 -4 -3 -1.5 0.5 3 3.5 1 -1|Against long echo.
Stand-up comedy|-4 -2 0 0 0 0.5 2 2 0.5 0|The comedian over the laughter.
Panel talk|-6 -4 -2 -1.5 0 1 2.5 2.5 0.5 -1|Several voices at once.
Voice memo|-10 -7 -3 0 0.5 0.5 1.5 1 -1 -5|Small recorders.
""",
"Film and TV": """
Film|4 3 1 0 -1 0 2 3 2 1|Some rumble, clear speech.
Action|5 4 2 0 -1 0 1.5 2.5 2 2|Impact, without losing the words.
Action, words first|1 1 -1 -2 -1 1 3.5 4 1.5 0|When effects drown the dialogue.
Explosions down|-8 -7 -5 -2 0 0.5 1.5 1.5 0 -1|Tames effects, keeps speech.
Drama|0 1 0.5 -0.5 0 0.5 1.5 2 1 0.5|Natural voices.
Comedy|-2 -1 0 0 0 1 2 2 1 0|Light and clear.
Horror|5 4 1 0 -1 -1 1 2.5 3 3|Deep drones and small noises.
Thriller|3 2 0 -1 0 0.5 2 3 2 1|Tension and whispers.
Science fiction|5 4 1.5 0 -1 -0.5 0.5 1.5 3 4|Wide, deep and glittering.
War film|4 5 3 0 -1 0 1.5 2 1 0|Cannons and commands.
Western|1 2 1 0 0 0 1 1.5 1 0|Open and dry.
Romance|1 1.5 1 0.5 0 0 0.5 0.5 1 1|Warm.
Documentary|-1 0 0.5 0 0 0.5 1.5 2 1.5 1|Narrator in front, nature around.
Nature film|-1 0 0 0 0 0 0.5 1.5 3 3.5|Birds, water, leaves.
Animation|1 2 1.5 0 0 0 0.5 1 1.5 1.5|Round and colourful.
Anime|1 2 1 0 0 0.5 0.5 -0.5 -1 1|Less sharp voices, music kept.
Children's film|-1 1 1 0.5 0 0 0 -1.5 -1.5 -1|Kind to the ears.
Musical|2 2 1 0 0 0.5 1.5 2 2 2|Songs and words.
Silent film with music|1 1.5 1 0 0 0 0 0.5 1 1|Only the music matters.
Black and white talkie|-4 -1 1 1 0.5 0 0 -2 -6 -10|Less hiss, rounder voices.
1980s television|-3 1 2 0.5 -0.5 -0.5 1 1.5 1 -2|Narrow old sound, opened a little.
Soap opera|-2 0 0 0 0 0.5 1.5 1.5 0.5 0|Studio voices.
Reality show|-4 -3 -2 -2 0 1 2 1.5 0 -1|Uneven clip-on microphones.
Talk show|-3 -1 0 -0.5 0 0.5 1.5 2 1 0|Host over audience.
Quiz show|-3 -1 0 0 0 0.5 1 1 0 -1|Less jingle, more questions.
Cooking show|-4 -3 -1.5 -1 0 0.5 1 0.5 -1 -2|Less clatter.
Home improvement|-4 -3 -2 -1 0 1 1 -1 -4 -4|Less drill.
Sports|-3 -2 -1 -1 0 1.5 3 2.5 0.5 -1|Commentator over the crowd.
Sports, in the stadium|3 3 1 0 -0.5 0 0.5 1 2 2|Crowd around you.
Football, commentator only|-6 -5 -4 -3 -1 2 4 3 -1 -3|Crowd far down.
Motorsport|-5 -5 -4 -3 -1 1.5 3 2 0 -1|Engines down, voices up.
Motorsport, engines|5 4 3 1 -0.5 0 1 1.5 1.5 1|Feel them go by.
Tennis and golf|-2 -1 0 0 0 0.5 1.5 2 2 1|Quiet voices and the ball.
Boxing and wrestling|3 4 2 0 0 0.5 1.5 1.5 0.5 0|Hits and commentators.
Wrestling, crowd down|-2 -1 -1 -2 -1 1 3 2.5 -1 -2|Voices over the hall.
Concert film|3 2.5 1 0 -0.5 0 1 1.5 2 2.5|Stage and hall.
Trailer, too loud|-4 -4 -3 -1 0 0 -1 -2 -2 -2|Tames trailers and adverts.
Video blog|-5 -3 -1 -1 0 0.5 1.5 1.5 0.5 0|Camera microphones.
Reaction video|-5 -4 -2 -1 0 1 2 1 -1 -2|Voice over the clip.
Unboxing and reviews|-5 -3 -1.5 -1 0 0.5 1.5 1 0 -1|Voice without the rustling.
""",
"Where it plays": """
Laptop|-12 -10 -4 3 2.5 0 1 2 2 1|Leaves out bass it can't play, adds body.
Thin laptop that rattles|-12 -12 -8 1 2 0 0 1 1 0|Stops the rattling.
Tablet|-12 -12 -7 2 3 1 -1 0 1 1|Fuller from small speakers.
Phone-sized speaker|-12 -12 -10 -2 3 2 0 -1 0 0|Less shrill.
TV's own speakers|-8 -3 3 2 0 -1 1 2.5 2 1|TVs have no deep bass and little mid-bass.
TV on the wall|-8 -5 -2 -1 0 0 1.5 3 2 1|Less boom from the wall, clearer voices.
TV in a cabinet|-6 -4 -5 -4 -1 1 2 3 2 1|Less boxy.
Soundbar without subwoofer|-4 2 3 1 -1 0 1 1.5 1 0|Fuller.
Soundbar, boomy subwoofer|-2 -4 -4 -1.5 0 0 1 1 1 0|Tighter.
Small bookshelf speakers|-4 3 3 1 0 0 0 0 1 1|A little more bass than they have.
Large floor speakers|0 -1 -1.5 -1 0 0 0 0 0.5 0.5|Leaner in normal rooms.
Speakers against the wall|-3 -3 -3 -1.5 0 0 0 0 0 0|A wall adds about 3 dB of bass.
Speakers in the corners|-6 -6 -5 -2.5 -0.5 0 0 0 0 0|Corners add up to twice that.
Speakers on a desk|0 0 -2 -3 -1 0 0 0.5 0.5 0|Against the desk's reflection.
Monitor's built-in speakers|-12 -12 -6 2 1 -1 0 2 2 1|Tiny speakers behind a screen.
Subwoofer too loud|-5 -6 -3 0 0 0 0 0 0 0|Back in balance.
Subwoofer missing|-8 2 3 1 0 0 0 0 0 0|Makes the most of small speakers.
Bare, echoing room|-2 -2 -1.5 -1 -1.5 -1 1.5 1 -1 -2|Less harsh.
Room full of carpet and sofas|1 1 0 0 0 0 0.5 1.5 3 4|Gives back treble the room swallows.
Small room that booms|-4 -5 -4 -2 0 0 0 0 0 0|Less boom.
Large room|3 2.5 1.5 0.5 0 0 0 1 1.5 2|Reaches the back.
Outdoors|4 4 3 1 0 0 1 2 3 3|No walls to help.
Kitchen, fan or rain|-4 -3 -1 0 1 2.5 4 4 2 0|Speech through noise.
Vacuum cleaner next door|-8 -5 -2 0 1 3 5 5 2 -1|As much as can be done.
Projector fan|-2 -1 0 0 0 1 2 2 1 0|Over a steady hum.
Thin walls|-12 -10 -7 -3 0 1 1 1 1 0|Bass is what neighbours hear.
Someone asleep next door|-12 -12 -9 -5 -2 0 0.5 0 -2 -4|Quiet words only.
Bluetooth box|-6 2 4 2 -1 0 1 1.5 2 1|Fuller.
Party speaker|5 6 3 0 -1 -1 1 2 3 3|Loud and lively.
Car stereo|0 -1 -3 -2 0 0 1 2 2 2|Cabins add bass; clearer over the road.
Meeting room|-8 -6 -4 -2 0 1 2.5 2.5 1 0|Ceiling speakers.
Open headphones|5 4 1.5 0 0 0 0 -0.5 0 0|Deep bass they lack.
Closed headphones that boom|-1 -2 -3 -3 -1 0 1 0.5 0 1|Cleaner.
Earbuds that don't seal|7 6 4 1 0 0 0 -1 0 0|Bass lost through the gap.
Bone conduction|5 5 3 0 -2 -1 0 1 3 5|Thin by nature.
In a train or plane|3 4 4 2 0 0 1.5 2.5 1.5 0|Over low engine noise.
Pillow speaker|-6 -2 1 1 0 0 1 2 2 0|Under cloth.
Glasses with speakers|-8 5 6 3 0 -1 -1 0 1 1|Very little bass.
Cheap headset|2 3 2 -1 -2 -1 -1 -2 1 2|Less honk and harshness.
""",
"Repair a recording": """
Wind and handling noise|-12 -12 -8 -3 0 0 0 0 0 0|Below about 120 Hz there's mostly rumble.
Traffic rumble|-12 -9 -5 -2 0 0 0 0 0 0|Streets and trains.
Mains hum|-8 -12 -6 -2 0 0 0 0 0 0|50 or 60 Hz and the octave above.
Air conditioning|-8 -6 -5 -3 -1 0 0 0 -1 -2|A steady rush.
Refrigerator and computer fans|-6 -5 -6 -4 -2 0 0.5 0 -2 -3|Low buzz and whirr.
Tape hiss|0 0 0 0 0 0 -1 -4 -8 -10|Cassettes and old tapes.
Record crackle|-3 0 0 0 0 0 -1 -3 -7 -11|Dust and scratches.
Muffled|-2 -2 -3 -3 -1.5 0 2.5 4.5 5 3|Opens it up.
Very muffled|-4 -4 -5 -5 -3 0 4 7.5 9 6|Microphone covered, or through a wall.
Muddy|0 -1 -3 -4.5 -2.5 0 1 1.5 1 0|Cuts 200 to 400 Hz.
Boxy|0 0 -1 -3.5 -4.5 -2 0.5 1 0.5 0|Small untreated rooms.
Harsh|1 1 0.5 0 0 0 -2.5 -5 -3.5 -2|Hard, digital sound.
Shrill and tinny|2 2.5 3 2.5 1 -1 -2.5 -4 -4 -3|Phones and small recorders.
Thin|2 4 4.5 3 1 0 -0.5 -1 0 0|Adds body.
Honky|0 0 0 0 -2 -5 -3 0 0 0|Like through a pipe.
Dull copy|0 0 0 0 0 0 1 3 5 6|Copies of copies.
Microphone under clothes|0 -1 -1.5 -1 0 -1 1 4 6 5|Cloth swallows treble.
Microphone too close|-6 -6 -5 -3 -1 0 1 1.5 1 0|Less boom and breath.
Microphone too far away|-4 -3 -3 -2 -1 0.5 2.5 3 1 -1|Less room.
Laptop microphone|-10 -8 -4 -2 -1 0 1 2 1 -3|Thin and noisy.
Telephone call|-12 -12 -8 2 1 0 -1 -1 -8 -12|Only 300 to 3400 Hz carry the call.
Video call|-8 -6 -3 0 0 0 1.5 2 1 -3|Compressed voices.
Two-way radio|-12 -12 -8 0 0 -1 -2 -3 -9 -12|Aircraft, police, walkie-talkie.
AM radio|-4 0 1 0 0 0 0 1.5 -4 -10|Narrow and noisy.
Short wave radio|-8 -5 0 1 0 0 0 -1 -8 -12|Whistles and noise.
Drone|-6 -6 -8 -9 -6 -3 -2 -2 -4 -5|Propellers.
Action camera in its case|-4 -2 -2 -3 -2 0 3 6 7 5|The case swallows treble.
Helmet camera|-12 -12 -9 -5 -2 0 1.5 2 0 -2|Wind.
Dashcam|-12 -10 -7 -4 -1 1 3 3 0 -3|Voices over the engine.
Security camera|-12 -10 -5 -1 0 2 4 4 -2 -8|As much speech as there is.
Doorbell camera|-12 -9 -5 -1 0 1 2 0 -3 -8|Harsh little microphone.
Body camera|-12 -10 -6 -3 0 1.5 3 3 -1 -5|Cloth noise and street.
Baby monitor|-12 -8 -3 0 0 0 0 -2 -5 -8|Softer noise.
Concert filmed on a phone|3 2 -1 -3 -2 -1 -1.5 -3 -1 2|Less blare.
Concert from the back|1 -1 -4 -5 -3 0 2 3 2 1|Closer to the stage.
Wedding video|-4 -3 -3 -2.5 -1 0.5 2.5 2.5 0.5 -1|Vows in a hall.
School play|-5 -4 -3 -2 -1 0.5 3 3.5 1 -1|Small voices far away.
Church or hall|-3 -2 -3 -3 -2 -0.5 2 3 1 0|Less echo.
Classroom|-6 -5 -3 -2 -1 0.5 2.5 3 1.5 0|Chairs and echo.
Courtroom|-8 -6 -4 -2 0 1 3 3 0 -3|Distant microphones.
Low-bitrate sound|0 0 0 0 0 0 0 -1 -3 -6|Hides swishing.
Clipped and distorted|0 0 0 0 0 -1 -3 -5 -6 -6|Less rasp.
Modern loud master|1 1 0 0 -0.5 -1 -1.5 -2 -1 0.5|Less fatigue.
Old camcorder|-6 -4 -1 0 0 0 0.5 1 -3 -6|Motor whine.
VHS|2 2 1 0 0 0 1 3 2 -8|Opens the linear track, without its hiss.
Screen recording|-6 -4 -1 0 0 0 1 1 0 -2|Voice over computer sound.
Underwater|-8 -4 0 2 1 0 1 3 4 2|Dull and boomy by nature.
""",
"Old media": """
Dolby B tape without decoder|0 0 0 0 0 -0.5 -2 -4.5 -6 -6|Recorded with Dolby B, played without: hiss and sharp treble.
Dolby C tape without decoder|0 0 0 0 -1 -3 -5 -7.5 -9 -8|Recorded with Dolby C, played without.
Worn cassette|1 1 0.5 0 0 0 1 3.5 4 -2|Treble that has faded.
Microcassette|-10 -6 0 1 0 0 1 1 -5 -10|Dictation machines.
Open reel, slow speed|1 1 0 0 0 0 0.5 2 1 -6|3¾ inches a second and less.
Acoustic recording (before 1925)|-12 -8 0 2 -2 -3 0 -1 -8 -12|Recorded through a horn.
Wire recording|-10 -5 0 1 0 -1 0 -1 -7 -12|Before tape.
Dictaphone cylinder|-12 -10 -2 2 -1 -2 0 -2 -10 -12|Wax cylinders.
8 mm film sound|-8 -3 1 1 0 0 0.5 0 -5 -10|Magnetic stripe and projector noise.
16 mm film sound|-6 -2 1 0.5 0 0 1 1 -5 -11|Narrow optical track.
MiniDisc, long play|0 0 0 0 0 0 0 -0.5 -1 -2|Softens compression.
Cartridge (8-track)|-2 1 1 0 0 0 1 2.5 2 -5|Dull and hissy.
""",
"Games": """
Footsteps|-9 -7 -4 -3 -1 1.5 3 4 2 0|Steps are around 2 to 4 kHz; rumble and mud go down.
Footsteps, gentler|-5 -4 -2.5 -2 -0.5 1 2 2.5 1.5 0|For long sessions.
Shooter, less harsh|-2 -1 0 -0.5 0 0 -1.5 -3 -2 -1|Softer gunfire.
Voice chat over the game|-6 -5 -3 -1 0 2 4 4 1 -1|Your team first.
Stream: player over game|-5 -4 -2.5 -1 0 1.5 3 2.5 0.5 -1|The streamer's voice.
Open world|4 3 1 0 -1 -1 0 1.5 2.5 3|Wide landscapes.
Racing|4 4 2 0 -1 0 1 2 1 0|Engine and tyres.
Flight|3 3 1 -1 0 0.5 2 2 0 0|Engine under the radio.
Horror game|5 3 1 0 0 -1 1 2.5 3 2|Small noises in the dark.
Strategy|1 1 0 0 0 0.5 1.5 1.5 1 1|Alerts and music.
Fighting game|3 4 2 0 -0.5 0 1 2 1.5 1|Hits with weight.
Rhythm game|4 4 2 0 -1 0 1.5 2.5 2 1|The beat.
Chip music|0 1 2 1 0 -1 -2 -3 -4 -5|Softer square waves.
Retro console|0 1 1 0.5 0 -0.5 -1 -1.5 -3 -6|Less hiss and edge.
Virtual reality|2 2 0 0 0 0 0.5 1.5 2 2|Direction cues in the treble.
""",
"Music": """
Rock|4 3 2 0.5 -1 -0.5 1 2 2.5 2.5|Drums and guitars.
Classic rock|2 2.5 2 0.5 -0.5 0 1 1.5 2 2|Thin old masters, fuller.
Hard rock|4 4 1.5 -1 -1.5 0 2 2.5 2 2|Bite.
Metal|4 4 0 -2 -2.5 0 2.5 3 2.5 2|Tight and sharp.
Black metal|2 3 2 0 -1 -1 -1 -1.5 -1 0|Softer wall of sound.
Punk|2 3 2 0 -1 0.5 2 2 1.5 1|Raw.
Indie|1.5 2 1 0 -0.5 0 1 1.5 2 2|Open.
Grunge|3 3 1.5 0 -1 0 1.5 1 1 1|Heavy.
Progressive|2 2 1 0 -0.5 0 0.5 1 2 2.5|Detail.
Pop|1 2 2 0.5 0 0.5 1.5 2 2 2|Voice and beat.
K-pop|3 3 1.5 0 -0.5 0.5 1.5 2 2.5 3|Shiny.
J-pop|1 2 1 0 0 0.5 0.5 0 1 2|Less sharp.
1980s pop|3 3 2 0 -0.5 0 0 0.5 1.5 2|Fuller than its masters.
Hip-hop|6 5 2.5 0 -1 0 1.5 1.5 1 1|Kick and words.
Trap|8 5 1 -1 -1 0 1 2 2.5 2|Sub bass and hi-hats.
Lo-fi|2 3 2 1 0 -0.5 -1.5 -3 -5 -8|Soft and dusty.
R&B and soul|4 4 2 0 -0.5 0 1 1 1.5 2|Warm voice.
Funk|2 4 2.5 0 -1 0 1.5 2 1.5 1|Bass guitar and snap.
Disco|3 4 2 0 -1 -0.5 0.5 1.5 2.5 2.5|Four on the floor.
House|5 5 2 0 -1 -0.5 0.5 1.5 2.5 2.5|Kick and hats.
Techno|6 5 1.5 -0.5 -1 -0.5 0 1.5 2 2|Deep kick.
Trance|4 4 1 0 -1 0 1 2 3 3.5|Wide and bright.
Drum and bass|7 5 1 -1 -1 0 1 2.5 3 2.5|Sub and breaks.
Dubstep|8 6 2 -1 -1.5 -0.5 1 2 2 1.5|The drop.
Hardstyle|5 6 3 -1 -1.5 0 1 1 1 1|Kick.
Synthwave|4 4 2 0 -0.5 0 0.5 1 2 2.5|Wide pads.
Ambient|3 2 1 0 -0.5 -1 -0.5 0 1.5 3|Space.
Industrial|4 4 1 -1 -0.5 0 1 0 0 0|Dense, less piercing.
Jazz|3 2.5 1.5 1.5 -0.5 -0.5 0 1 2 2.5|Double bass and cymbals.
Big band|1 1.5 1 0.5 0 0 -0.5 -1 0 1|Softer brass.
Smooth jazz|2 2.5 1.5 0 -0.5 0 0.5 1 1.5 1.5|Rounded.
Blues|2 3 2 0.5 0 0 1 1.5 1 0.5|Guitar and voice.
Country|1 2 1 0 0 0.5 1.5 2 2 1.5|Twang and words.
Bluegrass|0 1 1 0.5 0 0 0.5 0 1 1.5|Less piercing banjo.
Folk and acoustic|1 1.5 1.5 0.5 0 0 0.5 1.5 2 2|Wood and strings.
Singer and guitar|0 1 1.5 0.5 0 0.5 1.5 2 1.5 1|Close.
Reggae and dub|6 5 2 -0.5 -0.5 0 0.5 1 1.5 1|Bass first.
Ska|1 3 2 0 -0.5 0 1 1 1 1|Off-beat and horns.
Latin|2 3 1 0 -1 -0.5 0.5 1.5 3 3|Percussion.
Salsa|2 2.5 1 0 -0.5 0 0.5 0.5 2 2.5|Piano and horns.
Reggaeton|7 5 1.5 -0.5 -0.5 0 1.5 1.5 1.5 1.5|Beat and voice.
Bossa nova|1 2 1.5 0.5 0 0 0.5 1 1 1|Soft.
Flamenco|0 1 1 0 0 0.5 1.5 2 2 2|Fingers and feet.
Afrobeats|5 5 2 0 -0.5 0 1 1.5 2 2|Groove.
Gospel|2 2.5 1 0 0 0.5 1.5 1.5 1.5 1.5|Choir and organ.
Bollywood|3 3 1.5 0 -0.5 0 1 0.5 1.5 2|Less sharp strings.
Celtic|1 1 1 0 0 0 0 -0.5 1 2|Soft whistles.
Schlager and folk music|1 2 1 0 0 0.5 1 1 1 1|Clear voices.
Choir|0 0.5 0.5 0 0 0 0.5 1 1.5 2|Space.
Opera|0 1 1 0.5 0 0 -0.5 -1 0.5 1|Kind to high notes.
Orchestra|2.5 2 1.5 0.5 0 0 0 0.5 1.5 2.5|Hall and weight.
Chamber music|0.5 1 1 0.5 0 0 0 0.5 1 1.5|Wood.
Strings|0.5 1 1 0.5 0 0 -0.5 -1 0 1|Silky.
Piano|1 1.5 1 0 -0.5 0 0.5 1 1 1|Full and clear.
Church organ|5 3 1 0 0 0 0 0 0.5 1|The pedals.
Harpsichord|1 1.5 1 0.5 0 0 -0.5 -2 -2 -1|Less jangle.
Brass band|0.5 1 1 0 0 0 -0.5 -1.5 -0.5 0|Less blare.
Film score|4 3 1.5 0 -0.5 0 0.5 1 2 2.5|Big.
Game soundtrack|3 2.5 1 0 -0.5 0 0.5 1.5 2 2|Wide.
Live recording|2 1 -1 -1.5 -1 0 1 1.5 1.5 1.5|Less hall.
Demo tape|1 1 -1 -2 -1 0.5 1.5 2 1 -2|Cleaner.
""",
"Bring out or hide": """
Singing|-3 -2 -1 0 1 2 3 2 0 0|Voice in front.
Singing back (karaoke)|2 2 1 -1 -3 -5 -5 -3 0 1|Voice behind; it can't be removed.
Bass guitar|1 4 4 2 0 1 0 0 0 0|Line and fingers.
Kick drum|2 5 1 -2 -1 0 1 2 0 0|Thump and click.
Snare drum|0 0 0 3 0 0 1 3 1 0|Body and snap.
Cymbals|0 0 0 0 0 0 0 1 4 4|Shimmer.
Cymbals back|0 0 0 0 0 0 0 -2 -5 -4|Less wash.
Electric guitar|0 0 0 1 1 2 3 2 0 0|Forward.
Acoustic guitar|0 0 1 1 0 0 0 2 3 2|Strings.
Piano forward|0 0 0 1 1 1 2 2 0 0|Hammers.
Violin|0 0 0 0 1 0 1 2 2 1|Bow.
Cello|0 0 2 2 1 0 0 1 0 0|Warmth.
Flute|0 0 0 0 0 1 2 1 2 2|Breath.
Trumpet back|0 0 0 0 0 -1 -3 -3 -1 0|Less piercing.
Saxophone|0 0 0 1 2 1 1 1 0 0|Full.
Sub bass test|9 6 0 -4 -6 -8 -8 -8 -8 -8|Hear only what your subwoofer does.
Treble test|-12 -12 -12 -12 -10 -6 -2 2 4 4|Hear only what your tweeter does.
""",
"Rest": """
Whisper videos (ASMR)|-6 -4 -2 -1 0 0 1 3 4 4|Every little sound.
Whisper videos, softer|-6 -3 0 1 0.5 0 -0.5 -1 -2 -3|Without sharp S sounds.
Rain and sea|2 2 1 0 -1 -1.5 -1.5 -1.5 -2 -3|Rounder noise.
Forest and birds|-4 -3 -1 0 0 0 0 0 1 1|Less wind.
Fireplace|2 3 2 0 -1 -1 -1 -1 -1 -2|Deep crackle.
White noise, soft and deep|12 11 9 6 1 -3 -7 -10 -12 -12|As near to brown noise as ten bands come.
Falling asleep|0 1 1.5 1 0 -1 -2.5 -5 -7 -9|Nothing sharp.
Baby asleep|-8 -6 -2 0 0 0 -1.5 -4 -6 -8|No bass through the wall, no sharp sounds.
Meditation|2 2 1 0 -0.5 -1 -1.5 -2 -2 -1|Calm.
Studying|-1 0 0 0 -1 -2 -2 -2 -2 -2|Music that stays in the background.
Headache|-4 -3 -1 0 0 -0.5 -2 -5 -6 -6|As soft as it gets.
After a loud day|-1 0 0.5 0 0 -0.5 -1.5 -3.5 -3.5 -3|Easy on the ears.
""",
"Hearing": """
Sharp sounds hurt|0 0 0 0 0 -0.5 -2 -5 -5 -4|Softens 3 to 10 kHz.
Bass is uncomfortable|-9 -7 -4 -2 0 0 0.5 0.5 0 0|Takes away pressure.
Speech for older ears|-4 -3 -2 -1.5 0 1 3 5 6 4|Consonants and treble. Not a hearing aid.
""",
}

ORDER = ["Basics", "Speech", "Film and TV", "Quiet listening", "Where it plays", "Repair a recording", "Old media", "Hearing", "Games", "Music",
         "Bring out or hide", "Rest"]


def main():
    out: list[tuple] = [("Basics", "Flat", [0.0] * 10, "The original sound.", "")]
    worst = []
    for group, name, curve, anchor, note in STANDARD:
        high = 8000.0 if "78" in name else 12500.0 if group in ("Old media", "Quiet listening") or "film" in name.lower() else 16000.0
        low = 31.0
        g, err = fit(curve, anchor, low, high)
        if not anchor and group in ("Old media", "Film and TV"):  # these have a natural 0 dB: keep it if it's as good
            zero = curve(100 if name.startswith(("CD", "Cass", "FM")) else 1000)
            h, e = fit(lambda f: curve(f) - zero, True, low, high)
            if e <= err + .35:
                g, err = h, e
        worst.append((err, name, g))
        out.append((group, name, g, note, "standard"))
    for group, text in PRACTICE.items():
        for line in text.strip().splitlines():
            name, bands, note = line.split("|")
            g = [float(x) for x in bands.split()]
            assert len(g) == 10 and all(abs(x) <= MOST for x in g), (name, g)
            out.append((group, name, g, note, "practice"))
    phones = json.load(open(os.path.join(ROOT, "tools", "eq", "headphones.json"), encoding="utf-8"))
    for name, d in sorted(phones.items(), key=lambda x: x[0].lower()):
        assert len(d["bands"]) == 10 and all(abs(x) <= MOST for x in d["bands"]), name
        out.append(("Headphones", name, d["bands"], f"Corrected to the Harman target. Measured by {d['by']}, computed by AutoEq.", "measured"))
    out.sort(key=lambda p: (ORDER + ["Headphones"]).index(p[0]))
    names = [p[1] for p in out]
    assert len(set(names)) == len(names), [n for n in names if names.count(n) > 1]
    same = {}
    for p in out:
        same.setdefault(tuple(p[2]), []).append(p[1])
    print("with the same bands:", [v for v in same.values() if len(v) > 1])
    for err, name, g in sorted(worst, reverse=True):
        print(f"{err:5.2f} dB  {name:42} {g}")
    with open(os.path.join(ROOT, "egplayer", "eqpresets.py"), "w", encoding="utf-8", newline="\n") as f:
        f.write('"""The equalizer\'s presets: group, name, gains in dB (31 Hz … 16 kHz), what it\'s for, and where it comes from.\n'
                'Written by tools/make_eq_presets.py. Headphones: AutoEq, MIT licence (licenses/AutoEq-MIT.txt)."""\n\nPRESETS = [\n')
        for group, name, g, note, kind in out:
            f.write(f"    ({group!r}, {name!r}, {tuple(int(x) if float(x).is_integer() else x for x in g)!r}, {note!r}, {kind!r}),\n")
        f.write("]\n")
    print(len(out), "presets:", {g: sum(p[0] == g for p in out) for g in ORDER + ["Headphones"]})


if __name__ == "__main__":
    main()
