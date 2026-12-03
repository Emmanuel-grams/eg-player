"""Lyrics by listening, on this PC: whisper.cpp (the speech engine captions use, bin\\whisper) hears a song's words, each with when
it's sung. From them, lyrics written from nothing, or the lyrics there were timed line by line and word by word; and a translation
line (in English: what whisper translates to). Always a draft, kept apart from the song (lyrics.save_draft). No Qt in here: it runs
on a thread of its own."""
from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import struct
import subprocess
import threading
import unicodedata
from dataclasses import dataclass, field

from .. import captions, media, paths
from . import lyrics as lyr

RATE = captions.RATE
PIECE = 600.0       # seconds heard at once; a longer song is heard in pieces, cut where it's quiet
GAP = 0.55          # seconds without a word that end a line
LONG = 10           # words a line may have before a shorter pause ends it too
MOST = 14           # ... and the most it may have
BREAK = 5.0         # seconds without a word that leave an empty line (the music alone)
PER_WORD = 0.3      # seconds a word takes, where a word of the lyrics wasn't heard and there's nothing either side to go by
FULL = 3_000_000    # words × words aligned in full; more, held together by runs that are the same
DTW = {"fast": "base", "balanced": "small", "best": "large.v3.turbo"}   # whisper.cpp's names for the models' attention heads
LEAD = {"fast": 0.15, "balanced": 0.2, "best": 0.2}   # seconds DTW's times are later than the word begins, more or less (measured)
_SOUND = re.compile(r"music|instrumental|applause|laugh|singing|song|cheer|vocal|humm|whistl|noise|silence|beat|playing|"
                    r"musique|música|musik|musica", re.I)
_STOP = re.compile(r"[.?!…。？！][\"'”’)\]]*$")
_BREAK = re.compile(r"[,;:、，][\"'”’)\]]*$")
_LABEL = re.compile(r"^\s*[\[(].*[\])]\s*$|^\s*(chorus|verse|bridge|intro|outro|hook|refrain|pre-chorus)\b.*:\s*$", re.I)


class Cancelled(Exception):
    pass


class ListenError(Exception):
    pass


@dataclass
class Heard:
    # (begins, ends, the word with its punctuation, whether whisper began a piece of what it heard with it: most often a line)
    words: list[tuple[float, float, str, bool]] = field(default_factory=list)
    language: str = ""
    segments: list[tuple[float, float, str]] = field(default_factory=list)   # what was said, translated, in pieces


# ------------------------------------------------------------------------------------------- hearing
class Listener:
    """Hears songs, one after another; cancel() stops it at once. report(fraction) while it listens."""

    def __init__(self, model: str, language: str = "auto", vad: bool = True, report=None):
        """vad: what isn't speech left out before translating (not for the words: it moves their times)"""
        if model not in captions.MODELS:
            raise ListenError("No such speech model.")
        self.model = captions.MODELS[model]
        self.language = "" if language in ("", "auto") else language
        self.vad = vad
        self.report = report or (lambda f: None)
        self._stop = threading.Event()
        self._procs: set[subprocess.Popen] = set()
        self._lock = threading.Lock()

    def cancel(self):
        self._stop.set()
        with self._lock:
            for p in self._procs:
                try:
                    p.kill()
                except OSError:
                    pass

    @property
    def cancelled(self) -> bool:
        return self._stop.is_set()

    def _popen(self, args, **kw) -> subprocess.Popen:
        with self._lock:
            if self._stop.is_set():
                raise Cancelled
            try:
                p = subprocess.Popen(args, creationflags=media.CREATE_NO_WINDOW | media.BELOW_NORMAL, **kw)
            except OSError as e:
                raise ListenError("Security software blocked the speech engine (whisper-cli.exe)." if getattr(e, "winerror", 0) in
                                  (5, 225, 226, 1260) else f"The speech engine couldn't start: {e}") from e
            try:
                captions._tie(p)
            except OSError:
                pass
            self._procs.add(p)
            return p

    def _finish(self, p: subprocess.Popen):
        if p.poll() is None:
            p.kill()
        p.wait()
        with self._lock:
            self._procs.discard(p)

    def sound(self, path: str, begin: float = 0.0, end: float = 0.0) -> bytes:
        """The song as whisper hears it: 16 kHz, one channel, 16 bits; the deepest bass and what's over 8 kHz left out"""
        args = [paths.ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-nostdin", *media.LOCAL_ONLY]
        if begin > 0:
            args += ["-ss", f"{begin:.3f}"]
        if end > begin:
            args += ["-t", f"{end - begin:.3f}"]
        args += ["-i", path, "-map", "0:a:0", "-vn", "-sn", "-dn",
                 "-af", f"highpass=f=80,lowpass=f=7800,aresample={RATE}", "-ac", "1", "-f", "s16le", "pipe:1"]
        p = self._popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            out, err = p.communicate(timeout=600)
        except subprocess.TimeoutExpired:
            raise ListenError("The song took too long to read.")
        finally:
            self._finish(p)
        if self._stop.is_set():
            raise Cancelled
        if len(out) < RATE:
            raise ListenError("The song's sound couldn't be read." if p.returncode else "The song is too short to listen to.")
        return out[: len(out) & ~1]

    def hear(self, path: str, begin: float = 0.0, end: float = 0.0, translate: bool = False, pcm: bytes | None = None) -> Heard:
        """The words sung between begin and end (0: the end), each with its time from `begin` (where a song of a cue sheet
        begins, its own time); or, translate, what they mean in English, in pieces"""
        if not captions.available():
            raise ListenError("The speech engine isn't here.")
        if translate and not self.model.translates:
            raise ListenError(f"The {self.model.label} speech model can't translate: Fast or Balanced can.")
        vad = captions.models_dir() / captions.VAD_FILE
        source = captions.engine_exe().with_name(captions.VAD_FILE)
        if not vad.exists() or vad.stat().st_size != source.stat().st_size:
            shutil.copyfile(source, vad)
        pcm = pcm if pcm is not None else self.sound(path, begin, end)
        total = len(pcm) / 2 / RATE
        heard = Heard(language=self.language)
        at, rest = 0.0, pcm
        while rest:
            if len(rest) > PIECE * RATE * 2 * 1.2:
                piece = rest[: int(PIECE * RATE) * 2]
                cut = captions.quiet_cut(piece)
            else:
                piece, cut = rest, len(rest)
            got = self._listen(rest[:cut], at, total, translate, heard)
            (heard.segments if translate else heard.words).extend(got)
            at += cut / 2 / RATE
            rest = rest[cut:]
            if len(rest) < RATE // 5:
                break
        self.report(1.0)
        lead = 0.0 if translate else LEAD.get(self.model.key, 0.15)
        heard.words = [(max(0.0, a - lead), max(0.0, b - lead), w, f) for a, b, w, f in heard.words]
        heard.words = clean(heard.words)
        heard.segments = [(a, b, " ".join(t.split())) for a, b, t in heard.segments if t.strip() and not captions._NOISE.search(t.strip())
                          and not _SOUND.fullmatch(t.strip(" []()♪*.").strip())]
        return heard

    _count = 0

    def _listen(self, pcm: bytes, at: float, total: float, translate: bool, heard: Heard) -> list[tuple]:
        """What whisper hears in a piece of the song. Words: each token's time from how the model attends to the sound (DTW), far
        nearer where it's sung than the times it gives by itself; read from the file it writes (by a plain name, beside the
        models: never the user's folder in the arguments)"""
        m = self.model
        wav = (b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " +
               struct.pack("<IHHIIHH", 16, 1, 1, RATE, RATE * 2, 2, 16) + b"data" + struct.pack("<I", len(pcm)))
        threads = max(1, min(8, (os.cpu_count() or 2) // 2))
        Listener._count += 1
        name = f"lyrics-{os.getpid()}-{Listener._count}"
        out_file = captions.models_dir() / (name + ".json")
        args = [str(captions.engine_exe()), "-m", m.file, "-f", "-", "-l", heard.language or "auto", "-t", str(threads),
                "-sns", "-mc", "0", "-bs", str(m.beams), "-of", name]
        if self.vad and translate:  # (whisper.cpp moves the words' DTW times when it leaves out what isn't speech)
            args += ["--vad", "-vm", captions.VAD_FILE, "-vt", "0.35", "-vsd", "500", "-vp", "200"]
        if translate:
            args.append("-tr")
        else:
            args += ["-ojf", "-dtw", DTW[m.key], "-nfa"]   # DTW needs flash attention off
        p = self._popen(args, cwd=str(captions.models_dir()), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        log: list[str] = []

        def feed():
            try:
                p.stdin.write(wav + pcm)
                p.stdin.close()
            except OSError:
                pass

        def read_log():
            for raw in p.stderr:
                line = raw.decode("utf-8", "replace").strip()
                log.append(line)
                del log[:-20]
                g = captions._LANG.search(line)
                if g and not heard.language and float(g.group(2)) > 0.5:
                    heard.language = g.group(1)
        t_in = threading.Thread(target=feed, daemon=True)
        t_err = threading.Thread(target=read_log, daemon=True)
        t_in.start()
        t_err.start()
        out: list[tuple] = []
        try:
            for raw in p.stdout:
                if self._stop.is_set():
                    raise Cancelled
                c = captions.parse_line(raw.decode("utf-8", "replace"))
                if c is not None:
                    if translate:
                        out.append((at + c[0], at + c[1], c[2]))
                    if total > 0:
                        self.report(min(0.99, (at + c[1]) / total))
            p.wait()
            t_err.join(5)
            if self._stop.is_set():
                raise Cancelled
            if p.returncode:
                code = p.returncode & 0xFFFFFFFF
                why = {0xC0000135: "a part of it is missing", 0xC000001D: "this PC's processor is too old for it"}.get(code)
                detail = next((ln for ln in reversed(log) if ln.strip()), "")
                raise ListenError(f"The speech engine stopped: {why or detail or hex(code)}.")
            if not translate:
                try:
                    raw = out_file.read_bytes()
                except OSError:
                    raw = b""
                out = [(at + a, at + b, w, f) for a, b, w, f in words_of(raw)]
        finally:
            self._finish(p)
            try:
                out_file.unlink(missing_ok=True)
            except OSError:
                pass
        return out


def words_of(raw: bytes) -> list[tuple[float, float, str, bool]]:
    """The words in what whisper-cli writes with -ojf: its tokens put together (a token beginning with a space begins a word; in
    writing without spaces each token is one), each word from its first token's DTW time to the next word's. Tokens may end
    within a character: the bytes are put together before they're read."""
    try:
        j = json.loads(raw.decode("utf-8", "surrogateescape"))
    except ValueError:
        return []
    toks: list[tuple[float, float, str, bool]] = []
    for seg in j.get("transcription") or []:
        first = True
        for t in seg.get("tokens") or []:
            text = str(t.get("text", ""))
            if not text or text.startswith("[_"):
                continue
            off = t.get("offsets") or {}
            at = t.get("t_dtw", -1)
            at = at / 100 if isinstance(at, (int, float)) and at >= 0 else off.get("from", 0) / 1000
            toks.append((at, off.get("to", 0) / 1000, text, first))
            first = False
    words: list[list] = []
    for at, to, text, first in toks:
        whole = text.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
        if not words or first or text[:1].isspace() or captions._WIDE.search(whole) and not words[-1][4]:
            words.append([at, to, text, first, False])
        else:
            words[-1][1] = to
            words[-1][2] += text
        words[-1][4] = "\ufffd" in words[-1][2].encode("utf-8", "surrogateescape").decode("utf-8", "replace")  # not a whole character yet
    out = []
    for k, (at, to, text, first, _) in enumerate(words):
        w = text.encode("utf-8", "surrogateescape").decode("utf-8", "replace").strip()
        # where it ends: DTW gives where each begins; a word takes about this long, unless the next begins sooner
        took = min(1.2, 0.15 + 0.07 * len(norm(w)))
        end = min(words[k + 1][0], at + took) if k + 1 < len(words) else at + took
        out.append((at, max(at + 0.05, end), w, first))
    # DTW times keep their order only roughly
    for k in range(1, len(out)):
        if out[k][0] < out[k - 1][0]:
            a, b, w, f = out[k]
            out[k] = (out[k - 1][0], max(b, out[k - 1][0] + 0.05), w, f)
    return out


def clean(words: list[tuple]) -> list[tuple[float, float, str, bool]]:
    """The words alone: what whisper writes for the music ([Music], ♪), and empty ones, left out"""
    out: list[tuple[float, float, str, bool]] = []
    inside: list[tuple[float, float, str, bool]] = []
    carry = False   # a piece began with a word left out: the next one begins it
    for a, b, w, f in words:
        w = w.replace("♪", "").replace("♫", "").strip()
        f = f or carry
        if not w or re.fullmatch(r"[\W_]+", w) and not inside:
            carry = f
            continue
        carry = False
        if inside or w[0] in "[(":
            inside.append((a, b, w, f))
            if w[-1] in "])" or len(inside) > 8:
                said = " ".join(x[2] for x in inside)
                if not _SOUND.search(said):  # (oh, yeah): sung after all
                    out += inside
                inside = []
            continue
        out.append((a, b, w, f))
    if inside and not _SOUND.search(" ".join(x[2] for x in inside)):
        out += inside
    return out


# ------------------------------------------------------------------------------------------- written from nothing
def _line(words: list[tuple]) -> lyr.Line:
    text = " ".join(w[2] for w in words)
    text = re.sub(r"[.,;:]+$", "", text)
    if text[:1].islower():
        text = text[0].upper() + text[1:]
    shown = text.split(" ")
    if len(shown) != len(words):
        shown = [w[2] for w in words]
    return lyr.Line(words[0][0], text, [(w[0], x + " ") for w, x in zip(words, shown)])


def written(heard: Heard) -> list[lyr.Line]:
    """Lines from the words heard: a new one where whisper heard a new piece begin, at a breath, at the end of a sentence, or where
    one grows too long"""
    groups: list[list[tuple]] = []
    cur: list[tuple] = []
    for w in heard.words:
        if cur:
            gap, prev, n = w[0] - cur[-1][1], cur[-1][2], len(cur)
            if (w[3] and n >= 2 or gap >= GAP or n >= MOST or n >= LONG and gap >= 0.2 or _STOP.search(prev) and n >= 3
                    or _BREAK.search(prev) and n >= 6):
                groups.append(cur)
                cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    # what whisper makes up in the quiet ("Thank you."), alone and short
    keep = []
    for i, g in enumerate(groups):
        text = " ".join(w[2] for w in g)
        before = g[0][0] - groups[i - 1][-1][1] if i else 99.0
        after = groups[i + 1][0][0] - g[-1][1] if i + 1 < len(groups) else 99.0
        if captions._MADE_UP.match(text.strip()) and len(g) <= 4 and before >= 3 and after >= 3:
            continue
        keep.append(g)
    lines: list[lyr.Line] = []
    for i, g in enumerate(keep):
        if i and g[0][0] - keep[i - 1][-1][1] >= BREAK:
            lines.append(lyr.Line(keep[i - 1][-1][1] + 0.6, ""))
        lines.append(_line(g))
    return lines


# ------------------------------------------------------------------------------------------- the lyrics there were, timed
def norm(word: str) -> str:
    """A word as it sounds, more or less: small letters, no accents, no punctuation"""
    w = unicodedata.normalize("NFKD", word.lower())
    return "".join(c for c in w if c.isalnum())


def align(a: list[str], b: list[str]) -> list[tuple[int, int, int]]:
    """The words of the one against the other's, in order (Needleman-Wunsch): (i, j, score) for each pair: 2 the same, 1 alike,
    -1 neither (most likely the one misheard, between others that are the same). Long ones: runs of three or more the same
    (difflib) hold them together, and what's between them is aligned in full"""
    n, m = len(a), len(b)
    if not n or not m:
        return []
    sims: dict[tuple[str, str], int] = {}

    def sim(x, y):
        if x == y:
            return 2
        s = sims.get((x, y))
        if s is None:
            s = 1 if x and y and difflib.SequenceMatcher(None, x, y).ratio() >= 0.75 else -1
            sims[(x, y)] = s
        return s
    if n * m <= FULL:
        return _full(a, b, 0, 0, sim)
    out: list[tuple[int, int, int]] = []
    i0 = j0 = 0
    blocks = [x for x in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks() if x.size >= 3 or not x.size]
    for blk in blocks:
        if blk.a > i0 and blk.b > j0:
            if (blk.a - i0) * (blk.b - j0) <= FULL:
                out += _full(a[i0:blk.a], b[j0:blk.b], i0, j0, sim)
        out += [(blk.a + k, blk.b + k, 2) for k in range(blk.size)]
        i0, j0 = blk.a + blk.size, blk.b + blk.size
    return out


def _full(a: list[str], b: list[str], ia: int, jb: int, sim) -> list[tuple[int, int, int]]:
    n, m = len(a), len(b)
    if not n or not m:
        return []
    score = [list(range(0, -m - 1, -1))] + [[-i] + [0] * m for i in range(1, n + 1)]
    move = [bytearray([3]) * (m + 1)] + [bytearray([2]) + bytearray(m) for _ in range(n)]   # 1 diagonal, 2 up, 3 left
    for i in range(1, n + 1):
        row, up, mv, x = score[i], score[i - 1], move[i], a[i - 1]
        for j in range(1, m + 1):
            d = up[j - 1] + sim(x, b[j - 1])
            u = up[j] - 1
            l_ = row[j - 1] - 1
            if d >= u and d >= l_:
                row[j], mv[j] = d, 1
            elif u >= l_:
                row[j], mv[j] = u, 2
            else:
                row[j], mv[j] = l_, 3
    out = []
    i, j = n, m
    while i > 0 and j > 0:
        k = move[i][j]
        if k == 1:
            out.append((ia + i - 1, jb + j - 1, sim(a[i - 1], b[j - 1])))
            i, j = i - 1, j - 1
        elif k == 2:
            i -= 1
        else:
            j -= 1
    out.reverse()
    return out


def timed(plain: list[str], heard: Heard, begin: float = 0.0) -> tuple[list[lyr.Line], float]:
    """The lyrics there were (lines of text), each word with when it was heard, or between the ones heard either side; and how
    many of their words were heard (0-1)"""
    toks: list[tuple[int, str]] = []
    for i, text in enumerate(plain):
        if text.strip() and not _LABEL.match(text):
            toks += [(i, w) for w in text.split()]
    hw = heard.words
    pairs = align([norm(w) for _, w in toks], [norm(w[2]) for w in hw])
    n = len(toks)
    t0: list[float | None] = [None] * n
    t1: list[float | None] = [None] * n
    same = 0
    for i, j, s in pairs:
        # a word that isn't like the one heard counts only between ones that are (where else would it be)
        t0[i], t1[i] = hw[j][0], hw[j][1]
        same += s > 0
    for i, j, s in pairs:
        if s < 0:
            prev = next((k for k in range(i - 1, -1, -1) if t0[k] is not None), None)
            nxt = next((k for k in range(i + 1, n) if t0[k] is not None), None)
            if prev is None or nxt is None:
                t0[i] = t1[i] = None
    known = [k for k in range(n) if t0[k] is not None]
    if not known:
        # nothing heard of them: spread over the song, as best as can be
        start = hw[0][0] if hw else begin
        for k in range(n):
            t0[k], t1[k] = start + k * PER_WORD, start + (k + 1) * PER_WORD
    else:
        first, last = known[0], known[-1]
        for k in range(first - 1, -1, -1):
            t0[k] = max(begin, t0[k + 1] - PER_WORD)
            t1[k] = t0[k + 1]
        for k in range(last + 1, n):
            t0[k] = t1[k - 1]
            t1[k] = t0[k] + PER_WORD
        for x, y in zip(known, known[1:]):
            if y - x > 1:
                _between(toks, t0, t1, x, y)
    # never back in time
    for k in range(1, n):
        if t0[k] < t0[k - 1]:
            t0[k] = t0[k - 1]
    lines: list[lyr.Line] = []
    by_line: dict[int, list[int]] = {}
    for k, (i, _) in enumerate(toks):
        by_line.setdefault(i, []).append(k)
    for i, text in enumerate(plain):
        ks = by_line.get(i)
        if ks:
            lines.append(lyr.Line(t0[ks[0]], " ".join(text.split()), [(t0[k], toks[k][1] + " ") for k in ks]))
        else:
            lines.append(lyr.Line(-1.0, " ".join(text.split())))
    # empty lines and labels: where the music alone plays after the line before, or with the next line
    for i, x in enumerate(lines):
        if x.at >= 0:
            continue
        prev = next((k for k in range(i - 1, -1, -1) if k in by_line), None)
        nxt = next((lines[k] for k in range(i + 1, len(lines)) if k in by_line), None)
        end = t1[by_line[prev][-1]] if prev is not None else begin
        if nxt is None or not x.text and nxt.at - end >= BREAK:
            x.at = end + 0.6
        else:
            x.at = nxt.at
    for k in range(1, len(lines)):
        if lines[k].at < lines[k - 1].at:
            lines[k].at = lines[k - 1].at
    return lines, same / n if n else 0.0


def _took(word: str) -> float:
    """about how long a word takes to sing (speak, at least)"""
    return min(1.2, 0.15 + 0.07 * len(norm(word)))


def _between(toks, t0, t1, x, y):
    """Times for the words between two that were heard: those of the line of the one heard before go on after it, those of the
    next one's line come just before it (a line begins after a pause, not in the middle of it); whole lines between, spread
    over what's left, by their letters"""
    a, b = t1[x], t0[y]
    if b < a:
        b = a
    ks = list(range(x + 1, y))
    head = [k for k in ks if toks[k][0] == toks[x][0]]
    tail = [k for k in ks if toks[k][0] == toks[y][0] and toks[k][0] != toks[x][0]]
    mid = [k for k in ks if k not in head and k not in tail]
    need = sum(_took(toks[k][1]) for k in ks)
    if need >= b - a or not head and not tail:
        sizes = [len(toks[k][1]) + 1 for k in ks]
        whole, run = sum(sizes), 0
        for k, size in zip(ks, sizes):
            t0[k] = a + (b - a) * run / whole
            run += size
            t1[k] = a + (b - a) * run / whole
        return
    at = a
    for k in head:
        t0[k], at = at, at + _took(toks[k][1])
        t1[k] = at
    end = b
    for k in reversed(tail):
        t1[k], end = end, end - _took(toks[k][1])
        t0[k] = end
    if mid:
        sizes = [len(toks[k][1]) + 1 for k in mid]
        whole, run = sum(sizes), 0
        for k, size in zip(mid, sizes):
            t0[k] = at + (end - at) * run / whole
            run += size
            t1[k] = at + (end - at) * run / whole


def plain_lines(ly: lyr.Lyrics) -> list[str]:
    """The text of lyrics, line by line, to time"""
    return [x.text for x in ly.lines]
