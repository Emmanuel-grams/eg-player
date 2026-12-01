"""Automatic captions: whisper.cpp listens to a video's sound, on this PC, and writes an .srt file.

The sound is read with FFmpeg in pieces, starting where the video is being watched, and each piece goes through
whisper-cli (a separate low-priority process, bin\\whisper). Captions appear in the player as they are made.
"""
from __future__ import annotations

import ctypes
import hashlib
import http.client
import json
import os
import re
import shutil
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.request
from array import array
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from . import media, paths

RATE = 16000
FIRST_CHUNK, CHUNK = 45, 300  # seconds; the first is short so captions show up soon
TITLE = "Automatic captions"
HEADERS = {"User-Agent": "Lyrelight"}
_HOST = "https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/"
VAD_FILE = "silero.bin"

LANGUAGES = {
    "en": "English", "zh": "Chinese", "de": "German", "es": "Spanish", "ru": "Russian", "ko": "Korean", "fr": "French",
    "ja": "Japanese", "pt": "Portuguese", "tr": "Turkish", "pl": "Polish", "ca": "Catalan", "nl": "Dutch", "ar": "Arabic",
    "sv": "Swedish", "it": "Italian", "id": "Indonesian", "hi": "Hindi", "fi": "Finnish", "vi": "Vietnamese", "he": "Hebrew",
    "uk": "Ukrainian", "el": "Greek", "ms": "Malay", "cs": "Czech", "ro": "Romanian", "da": "Danish", "hu": "Hungarian",
    "ta": "Tamil", "no": "Norwegian", "th": "Thai", "ur": "Urdu", "hr": "Croatian", "bg": "Bulgarian", "lt": "Lithuanian",
    "la": "Latin", "mi": "Maori", "ml": "Malayalam", "cy": "Welsh", "sk": "Slovak", "te": "Telugu", "fa": "Persian",
    "lv": "Latvian", "bn": "Bengali", "sr": "Serbian", "az": "Azerbaijani", "sl": "Slovenian", "kn": "Kannada",
    "et": "Estonian", "mk": "Macedonian", "br": "Breton", "eu": "Basque", "is": "Icelandic", "hy": "Armenian",
    "ne": "Nepali", "mn": "Mongolian", "bs": "Bosnian", "kk": "Kazakh", "sq": "Albanian", "sw": "Swahili", "gl": "Galician",
    "mr": "Marathi", "pa": "Punjabi", "si": "Sinhala", "km": "Khmer", "sn": "Shona", "yo": "Yoruba", "so": "Somali",
    "af": "Afrikaans", "oc": "Occitan", "ka": "Georgian", "be": "Belarusian", "tg": "Tajik", "sd": "Sindhi",
    "gu": "Gujarati", "am": "Amharic", "yi": "Yiddish", "lo": "Lao", "uz": "Uzbek", "fo": "Faroese", "ht": "Haitian Creole",
    "ps": "Pashto", "tk": "Turkmen", "nn": "Nynorsk", "mt": "Maltese", "sa": "Sanskrit", "lb": "Luxembourgish",
    "my": "Burmese", "bo": "Tibetan", "tl": "Tagalog", "mg": "Malagasy", "as": "Assamese", "tt": "Tatar", "haw": "Hawaiian",
    "ln": "Lingala", "ha": "Hausa", "ba": "Bashkir", "jw": "Javanese", "su": "Sundanese", "yue": "Cantonese",
}


class CaptionError(Exception):
    pass


class Cancelled(Exception):
    pass


# ------------------------------------------------------------------------------------------- engine and models
@dataclass(frozen=True)
class Model:
    key: str
    label: str
    note: str
    file: str
    size: int
    sha256: str
    translates: bool
    beams: int  # more: about a tenth fewer mistakes, a sixth slower (a lot slower with the largest model)


MODELS = {m.key: m for m in (
    Model("fast", "Fast", "for older PCs, or when a rough version is enough", "ggml-base-q5_1.bin", 59_707_625,
          "422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898", True, 5),
    Model("balanced", "Balanced", "good for most videos", "ggml-small-q5_1.bin", 190_085_487,
          "ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb", True, 5),
    Model("best", "Best", "most accurate, needs a fast PC", "ggml-large-v3-turbo-q5_0.bin", 574_041_195,
          "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2", False, 2),
)}


def engine_exe() -> Path:
    return paths.bin_dir() / "whisper" / "whisper-cli.exe"


def available() -> bool:
    return engine_exe().exists()


def models_dir() -> Path:
    d = paths.data_dir() / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def has_model(key: str) -> bool:
    m = MODELS[key]
    f = models_dir() / m.file
    return f.is_file() and f.stat().st_size == m.size


def default_model() -> str:
    return "balanced" if (os.cpu_count() or 4) >= 8 else "fast"


def download_model(key: str, progress, cancel: threading.Event) -> None:
    """Fetches a speech model and checks it against its known SHA-256."""
    m = MODELS[key]
    dest = models_dir() / m.file
    if has_model(key):
        return
    if shutil.disk_usage(dest.parent).free < m.size * 1.2:
        raise CaptionError("There isn't enough free disk space for the speech model.")
    part = dest.with_suffix(".part")
    done, tries, total, problem = 0, 0, 0, ""
    try:
        with open(part, "wb") as out:
            while done < m.size:
                at = done
                try:
                    req = urllib.request.Request(_HOST + m.file, headers={**HEADERS, **({"Range": f"bytes={done}-"} if done else {})})
                    with urllib.request.urlopen(req, timeout=30) as src:
                        if done and src.status != 206:  # this server always sends the whole file
                            done = at = 0
                            out.seek(0)
                            out.truncate()
                        while done < m.size:
                            if cancel.is_set():
                                raise Cancelled
                            block = src.read(1 << 18)
                            if not block:
                                break
                            out.write(block)
                            done += len(block)
                            progress(done, m.size)
                except urllib.error.HTTPError as e:
                    raise CaptionError(f"The speech model couldn't be downloaded (the server answered {e.code}).") from e
                except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as e:
                    problem = str(getattr(e, "reason", e))
                if done < m.size:  # the connection broke: carry on from here, unless it keeps getting nowhere
                    tries = 0 if done - at > 1 << 20 else tries + 1
                    total += 1
                    if tries > 3 or total > 25 or (total > 3 and not at):
                        raise CaptionError(f"The speech model couldn't be downloaded ({problem or 'the connection was lost'}).")
                    if cancel.wait(1.5 * tries):
                        raise Cancelled
        if hashlib.sha256(part.read_bytes()).hexdigest() != m.sha256:
            raise CaptionError("The downloaded speech model failed its SHA-256 check and was discarded.")
        os.replace(part, dest)
    except OSError as e:
        raise CaptionError(f"The speech model couldn't be saved ({e}).") from e
    finally:
        part.unlink(missing_ok=True)


def remove_models() -> int:
    """Deletes the downloaded models; returns the bytes freed."""
    freed = 0
    for f in models_dir().glob("*"):
        try:
            size = f.stat().st_size
            f.unlink()
            freed += size
        except OSError:
            pass
    return freed


def models_size() -> int:
    return sum(f.stat().st_size for f in models_dir().glob("*.bin"))


# ------------------------------------------------------------------------------------------- caption files
def _store() -> Path:
    d = paths.data_dir() / "captions"
    d.mkdir(parents=True, exist_ok=True)
    return d


def srt_for(path: str) -> Path:
    """Where a video's captions are kept. The name depends on the file's size and date, so a changed video that
    reuses the name doesn't get the old captions."""
    return _store() / f"{media._cache_key(path, 'captions')}.srt"


def finished_captions(path: str) -> tuple[Path, str] | None:
    """(file, language) if this video's captions were completed."""
    srt = srt_for(path)
    try:
        return (srt, language_of(srt)) if srt.with_suffix(".json").exists() and srt.stat().st_size > 0 else None
    except OSError:
        return None


def language_of(srt: str | Path) -> str:
    try:
        return str(json.loads(Path(srt).with_suffix(".json").read_text(encoding="utf-8")).get("language") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def sweep() -> None:
    """Removes half-made captions left behind by a crash."""
    for f in _store().glob("*.live.*"):
        try:
            if time.time() - f.stat().st_mtime > 24 * 3600:
                f.unlink()
        except OSError:
            pass


Caption = tuple[float, float, str]  # also one word, whose text then starts with a space (none in Chinese, Japanese…)
PAUSE = 0.7
_TIME = re.compile(r"^\[(\d+):(\d\d):(\d\d)\.(\d{3}) --> (\d+):(\d\d):(\d\d)\.(\d{3})\]  (.*)$")
_STOP = re.compile(r"[.?!…。？！][\"'”’)\]]*$")          # ends a sentence
_BREAK = re.compile(r"[.?!…。？！,;:、，][\"'”’)\]]*$")    # … or a part of one
_ABBREVIATIONS = {"mr.", "mrs.", "ms.", "dr.", "st.", "vs.", "jr.", "sr.", "prof.", "no."}
_LANG = re.compile(r"auto-detected language: (\w+) \(p = ([\d.]+)\)")
_NOISE = re.compile(r"^[\s♪*\[(].*[\s♪*\])]$|^[\W_]+$|amara\.org", re.I)
_MADE_UP = re.compile(r"^(you|thank you( so much| very much)?|thanks|thank you for watching|thanks for watching|bye|okay|oh)[.!]*$", re.I)
_WIDE = re.compile(r"[ᄀ-ᇿ぀-ヿ㐀-鿿가-힯豈-﫿＀-￯]")


def parse_line(line: str) -> Caption | None:
    """A word (or, in languages without spaces, a phrase) as whisper-cli prints it, or None."""
    m = _TIME.match(line.rstrip())
    if m is None or not m.group(9).strip():
        return None
    n = [int(x) for x in m.groups()[:8]]
    return n[0] * 3600 + n[1] * 60 + n[2] + n[3] / 1000, n[4] * 3600 + n[5] * 60 + n[6] + n[7] / 1000, m.group(9)


def build_captions(words: list[Caption]) -> list[Caption]:
    """Readable captions from single words: split at pauses, then at the ends of sentences, then by length."""
    out: list[Caption] = []
    for group in _groups(words):
        for part in _sentences(group):
            out += _fit(part)
    return [c for c in out if not _NOISE.search(c[2])]


def _text(words: list[Caption]) -> str:
    return " ".join("".join(w[2] for w in words).split())


def _groups(words: list[Caption]) -> list[list[Caption]]:
    """Words without a pause between them. The engine listens with the silences cut out, so it can put the first
    words after a pause before it, or the last ones behind it; the punctuation shows where they belong."""
    words = list(words)
    for i, (t0, t1, text) in enumerate(words):  # a word stretched over a silence
        word = text.strip()
        if " " not in word and t1 - t0 > max(1.2, 0.6 + 0.12 * len(word)):
            normal = 0.2 + 0.07 * len(word)
            begins = i > 0 and _BREAK.search(words[i - 1][2].strip()) and not _STOP.search(word)
            words[i] = (t1 - normal, t1, text) if begins else (t0, t0 + normal, text)
    cuts = []
    last = 0
    for i in range(len(words) - 1):
        if words[i + 1][0] - words[i][1] < PAUSE or i + 1 <= last:
            continue
        cut = i + 1
        if not _BREAK.search(words[i][2].strip()):
            back = next((k for k in (i - 1, i - 2, i - 3) if k >= last and _BREAK.search(words[k][2].strip())), None)
            ahead = next((k for k in (i + 1, i + 2) if k < len(words) and _STOP.search(words[k][2].strip())), None)
            if back is None and i - last < 3 and words[i + 1][2].strip()[:1].islower():
                back, cut = last - 1, last  # a few words in the middle of a silence: they begin what follows
            if back is not None:
                cut, t = back + 1, words[i + 1][0]
                for n in range(i, back, -1):
                    words[n] = (t - 0.3, t, words[n][2])
                    t -= 0.3
            elif ahead is not None and words[i + 1][2].strip()[:1].islower():
                cut, t = ahead + 1, words[i][1]
                for n in range(i + 1, ahead + 1):
                    words[n] = (t, t + 0.3, words[n][2])
                    t += 0.3
        if cut > last:
            cuts.append(cut)
            last = cut
    edges = [0, *cuts, len(words)]
    return [words[a:b] for a, b in zip(edges, edges[1:]) if b > a]


def _sentences(words: list[Caption]) -> list[list[Caption]]:
    """Sentences; very short neighbours stay together."""
    parts, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        word = w[2].strip()
        following = words[i + 1][2].strip()[:1] if i + 1 < len(words) else ""
        if _STOP.search(word) and word.lower() not in _ABBREVIATIONS and not following.islower():
            parts.append(cur)
            cur = []
    if cur:
        parts.append(cur)
    out: list[list[Caption]] = []
    for p in parts:
        if out and len(_text(out[-1])) + len(_text(p)) < 42 and p[0][0] - out[-1][-1][1] < 0.5:
            out[-1] = out[-1] + p
        else:
            out.append(p)
    return out


def _fit(words: list[Caption]) -> list[Caption]:
    """Cuts a long sentence into captions of at most two lines, near the middle and at a comma if there is one."""
    text = _text(words)
    t0, t1 = words[0][0], words[-1][1]
    if len(words) < 2:
        return split_caption(t0, t1, text)
    if len(text) <= (40 if _WIDE.search(text) else 84) and (t1 - t0 <= 7 or len(words) < 4):
        return [(t0, t1, text)]
    best, cost, n = 1, 1e9, 0
    for i in range(1, len(words)):
        n += len(words[i - 1][2])
        prev = words[i - 1][2].strip()
        c = abs(n - len(text) / 2) + (0 if _STOP.search(prev) else 8 if _BREAK.search(prev) else 22)
        if c < cost:
            best, cost = i, c
    return _fit(words[:best]) + _fit(words[best:])


def split_caption(t0: float, t1: float, text: str) -> list[Caption]:
    """Cuts a long caption into readable ones, at the end of a sentence or between words."""
    limit = 40 if _WIDE.search(text) else 84
    if len(text) <= limit:
        return [(t0, t1, text)]
    mid = len(text) / 2
    best, cost = 0, 1e9
    for m in re.finditer(r"[.?!…。？！]\s*|[,;:、，]\s*|\s+", text):
        i = m.end()
        if 0 < i < len(text):
            c = abs(i - mid) + (0 if m.group()[0] in ".?!…。？！" else 12 if m.group()[0] in ",;:、，" else 24)
            if c < cost:
                best, cost = i, c
    if not best:
        best = int(mid)
    t = t0 + (t1 - t0) * best / len(text)
    return split_caption(t0, t, text[:best].strip()) + split_caption(t, t1, text[best:].strip())


def tidy(captions: list[Caption]) -> list[Caption]:
    """In order, readable lengths, no overlaps, and without what speech models make up: endless repeats, and a lone
    "Thank you." in the middle of music."""
    out: list[Caption] = []
    captions = sorted(captions)
    for i, (t0, t1, text) in enumerate(captions):
        if _MADE_UP.match(text) and (not i or t0 - captions[i - 1][1] > 8) \
                and (i + 1 == len(captions) or captions[i + 1][0] - t1 > 8):
            continue
        if len(out) >= 2 and out[-1][2] == text and out[-2][2] == text and t0 - out[-1][1] < 3:
            continue
        t1 = max(t1, t0 + 0.8)
        t1 = min(t1, t0 + 2.5 + len(text) * (0.2 if _WIDE.search(text) else 0.09))  # not left on screen through silence
        if out and out[-1][1] > t0:
            p0, _, ptext = out[-1]
            out[-1] = (p0, max(p0 + 0.1, t0), ptext)
        out.append((t0, t1, text))
    return out


def _wrap(text: str) -> str:
    if len(text) <= 42 or " " not in text:
        return text
    mid, cut = len(text) / 2, -1
    for i, ch in enumerate(text):
        if ch == " " and (cut < 0 or abs(i - mid) < abs(cut - mid)):
            cut = i
    return text[:cut] + "\n" + text[cut + 1:]


def to_srt(captions: list[Caption]) -> str:
    def stamp(t):
        ms = max(0, int(round(t * 1000)))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    return "".join(f"{i}\n{stamp(a)} --> {stamp(b)}\n{_wrap(text)}\n\n" for i, (a, b, text) in enumerate(captions, 1))


# ------------------------------------------------------------------------------------------- one job
class _Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [("times", ctypes.c_int64 * 2), ("flags", wintypes.DWORD), ("sets", ctypes.c_size_t * 2),
                ("active", wintypes.DWORD), ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
                ("scheduling", wintypes.DWORD), ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]


_job_handle: int | None = None
_job_lock = threading.Lock()


def _tie(p: subprocess.Popen) -> None:
    """Windows ends this process together with Lyrelight, even if Lyrelight crashes or is killed."""
    global _job_handle
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = wintypes.HANDLE
    with _job_lock:
        if _job_handle is None:
            _job_handle = k.CreateJobObjectW(None, None) or 0
            info = _Limits(flags=0x2000 | 0x400)  # kill on close, no crash dialogs
            k.SetInformationJobObject(wintypes.HANDLE(_job_handle), 9, ctypes.byref(info), ctypes.sizeof(info))
    k.AssignProcessToJobObject(wintypes.HANDLE(_job_handle), wintypes.HANDLE(int(p._handle)))


@dataclass
class Request:
    path: str
    duration: float
    start: float = 0.0       # begin here (where the video is being watched)
    stream: int | None = None  # FFmpeg's number of the sound track
    language: str = "auto"
    model: str = "balanced"
    translate: bool = False
    beside: bool = False     # also save an .srt next to the video
    auto: bool = False       # started by the "videos without subtitles" setting
    live: str = ""           # (set by the job) the file that grows while it runs


class Job:
    """Runs on its own thread. `report(kind, value)`: "progress" (0…1), "captions" (n so far)."""

    _count = 0

    def __init__(self, req: Request, report):
        self.req = req
        self.report = report
        self.captions: list[Caption] = []
        self._words: list[Caption] = []  # of the piece being listened to
        self.language = "" if req.language == "auto" else req.language
        self.done_seconds = 0.0
        self.complete = False
        self._stop = threading.Event()
        self._procs: set[subprocess.Popen] = set()
        self._lock = threading.Lock()
        self._saved = 0.0
        Job._count += 1
        srt = srt_for(req.path)  # earlier captions stay as they are until these are complete
        self.live = srt.with_name(f"{srt.stem}.{os.getpid()}-{Job._count}.live.srt")
        req.live = str(self.live)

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

    # ---- processes
    def _popen(self, args, **kw) -> subprocess.Popen:
        with self._lock:
            if self._stop.is_set():
                raise Cancelled
            p = subprocess.Popen(args, creationflags=media.CREATE_NO_WINDOW | media.BELOW_NORMAL, **kw)
            _tie(p)
            self._procs.add(p)
            return p

    def _finish(self, p: subprocess.Popen):
        if p.poll() is None:
            p.kill()
        p.wait()
        with self._lock:
            self._procs.discard(p)

    # ---- the work
    def run(self) -> Path:
        r = self.req
        vad = models_dir() / VAD_FILE  # next to the models, so whisper-cli gets plain names without the user's folder
        source = engine_exe().with_name(VAD_FILE)
        if not vad.exists() or vad.stat().st_size != source.stat().st_size:
            shutil.copyfile(source, vad)
        start = r.start if 60 < r.start < r.duration - 30 else 0.0
        spans = [(start, r.duration), (0.0, start)] if start else [(0.0, r.duration)]
        for a, b in spans:
            self._span(a, b)
        if self._stop.is_set():
            raise Cancelled
        made = tidy(self.captions)
        if not made:
            raise CaptionError("No speech was found in this video.")
        srt = srt_for(r.path)
        lang = "en" if r.translate else self.language
        self._put(srt, to_srt(made))
        srt.with_suffix(".json").write_text(json.dumps({"language": lang, "model": r.model, "video": r.path}), encoding="utf-8")
        self.complete = True
        if r.beside:
            self._save_beside(srt, lang)
        return srt

    def _span(self, a: float, b: float):
        """Captions for the sound between two times."""
        r = self.req
        ff = self._popen([paths.ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-nostdin", *media.LOCAL_ONLY,
                          "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", r.path,
                          "-map", f"0:{r.stream}" if r.stream is not None else "0:a:0", "-vn", "-sn", "-dn",
                          "-af", f"aresample={RATE}:async=1:first_pts=0", "-ac", "1", "-f", "s16le", "pipe:1"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        errors: list[bytes] = []
        threading.Thread(target=lambda: errors.append(ff.stderr.read()[-2000:]), daemon=True).start()
        try:
            at, rest, size, heard = a, b"", FIRST_CHUNK, False
            while not self._stop.is_set():
                want = size * RATE * 2 - len(rest)
                data = rest + (ff.stdout.read(want) if want > 0 else b"")
                if len(data) < RATE // 5:  # under 0.1 s
                    break
                heard = True
                last = len(data) < size * RATE * 2
                cut = len(data) & ~1 if last else quiet_cut(data)
                self._listen(data[:cut], at)
                seconds = cut / 2 / RATE
                at += seconds
                rest = data[cut:]
                self.done_seconds += seconds
                self._progress()
                size = CHUNK
                if last:
                    break
            if not heard and not self._stop.is_set() and b - a > 1:
                ff.wait(20)
                if ff.returncode:
                    raise CaptionError("The sound of this video couldn't be read.")
        finally:
            self._finish(ff)
        if self._stop.is_set():
            raise Cancelled

    def _listen(self, pcm: bytes, at: float):
        # -vt / -vsd / -vp: the standard silence skipping loses quiet first words and chops up sentences;
        # -mc 0 and -sns keep it from repeating itself in music
        r, model = self.req, MODELS[self.req.model]
        wav = (b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " +
               struct.pack("<IHHIIHH", 16, 1, 1, RATE, RATE * 2, 2, 16) + b"data" + struct.pack("<I", len(pcm)))
        threads = max(1, min(8, (os.cpu_count() or 2) // 2))
        args = [str(engine_exe()), "-m", model.file, "-f", "-", "-l", self.language or "auto", "-t", str(threads),
                "--vad", "-vm", VAD_FILE, "-vt", "0.35", "-vsd", "500", "-vp", "200", "-sns", "-mc", "0",
                "-bs", str(model.beams),
                "-ml", "1", "-sow",  # one word per line, each with its own times
                "-of", "captions"]  # writes no file, but without a name it prints nothing when the sound is piped in
        if r.translate and model.translates:
            args.append("-tr")
        try:
            p = self._popen(args, cwd=str(models_dir()), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
        except OSError as e:
            raise CaptionError("Security software blocked the speech engine (whisper-cli.exe)."
                               if getattr(e, "winerror", 0) in (5, 225, 226, 1260) else f"The speech engine couldn't start: {e}") from e
        log: list[str] = []
        t_in = threading.Thread(target=self._feed, args=(p, wav + pcm), daemon=True)
        t_err = threading.Thread(target=self._read_log, args=(p, log), daemon=True)
        t_in.start()
        t_err.start()
        try:
            for raw in p.stdout:
                if self._stop.is_set():
                    raise Cancelled
                c = parse_line(raw.decode("utf-8", "replace"))
                if c is not None:
                    self._words.append((at + c[0], at + c[1], c[2]))
                    self._progress(max(0.0, c[1]))
                    self._write_live()
            self.captions += build_captions(self._words)
            self._words = []
            p.wait()
            t_err.join(5)
            if self._stop.is_set():
                raise Cancelled
            if p.returncode:
                code = p.returncode & 0xFFFFFFFF
                why = {0xC0000135: "a part of it is missing", 0xC000001D: "this PC's processor is too old for it"}.get(code)
                detail = next((ln for ln in reversed(log) if ln.strip()), "")
                raise CaptionError(f"The speech engine stopped: {why or detail or hex(code)}.")
        finally:
            self._finish(p)

    @staticmethod
    def _feed(p, data):
        try:
            p.stdin.write(data)
            p.stdin.close()
        except OSError:
            pass

    def _read_log(self, p, log: list[str]):
        for raw in p.stderr:
            line = raw.decode("utf-8", "replace").strip()
            log.append(line)
            del log[:-20]
            m = _LANG.search(line)
            if m and not self.language and float(m.group(2)) > 0.5:
                self.language = m.group(1)  # the rest of the video is taken to be in the same one

    def _progress(self, extra: float = 0.0):
        if self.req.duration > 0:
            self.report("progress", min(1.0, (self.done_seconds + extra) / self.req.duration))

    def _write_live(self):
        now = time.monotonic()
        if now - self._saved >= (1.0 if len(self.captions) < 6 else 4.0):
            self._saved = now
            made = self.captions + build_captions(self._words)
            self._put(self.live, to_srt(tidy(made)))
            self.report("captions", len(made))

    @staticmethod
    def _put(dest: Path, text: str):
        tmp = dest.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        try:
            os.replace(tmp, dest)
        except PermissionError:  # the player is reading it at this moment
            dest.write_text(text, encoding="utf-8")
            tmp.unlink(missing_ok=True)

    def _save_beside(self, srt: Path, lang: str):
        p = Path(self.req.path)
        dest = p.with_name(f"{p.stem}.auto.{lang or 'und'}.srt")
        try:
            shutil.copyfile(srt, dest)
        except OSError as e:
            raise CaptionError(f"The captions are ready, but couldn't be saved next to the video ({e.strerror}).") from e


def quiet_cut(data: bytes, search: float = 15.0) -> int:
    """Byte position of the quietest moment in the last seconds, so no word is cut in half."""
    n = min(len(data) // 2, int(search * RATE))
    first = len(data) // 2 - n
    a = array("h")
    a.frombytes(data[first * 2:(first + n) * 2])
    step = RATE // 10
    levels = [sum(map(abs, a[i:i + step])) for i in range(0, n - step + 1, step)]
    if len(levels) < 5:
        return len(data) & ~1
    # 0.3 s windows; the latest of equally quiet ones
    best = min(range(1, len(levels) - 1), key=lambda i: (levels[i - 1] + levels[i] + levels[i + 1], -i))
    return (first + best * step + step // 2) * 2


# ------------------------------------------------------------------------------------------- Qt side
class CaptionManager(QObject):
    """Runs one caption job at a time."""

    started = Signal(object)               # Request
    progress = Signal(object, float)       # Request, 0…1
    updated = Signal(object, str)          # Request, .srt file that changed
    finished = Signal(object, str, str)    # Request, .srt file ("" unless complete), message ("" = stopped by the user)
    _report = Signal(object, str, float)
    _ended = Signal(object, str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.job: Job | None = None
        self._closing = False
        threading.Thread(target=sweep, daemon=True).start()
        self._report.connect(self._on_report)
        self._ended.connect(self._on_ended)

    @property
    def running(self) -> Request | None:
        return self.job.req if self.job is not None else None

    def start(self, req: Request):
        self.stop()
        job = Job(req, lambda kind, value: self._emit(self._report, job, kind, float(value)))
        self.job = job
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        self.started.emit(req)

    def stop(self):
        job, self.job = self.job, None
        if job is not None:
            job.cancel()
            self.finished.emit(job.req, "", "")

    def shutdown(self):
        self._closing = True
        job, self.job = self.job, None
        if job is not None:
            job.cancel()

    def _emit(self, signal, *args):  # thread
        if not self._closing:
            try:
                signal.emit(*args)
            except RuntimeError:  # the window is gone
                pass

    def _run(self, job: Job):  # thread
        srt, msg = "", ""
        try:
            srt = str(job.run())
            msg = "Captions are ready"
        except Cancelled:
            pass
        except CaptionError as e:
            msg = str(e)
            if job.complete:  # only saving the copy next to the video went wrong
                srt = str(srt_for(job.req.path))
        except Exception as e:  # never lose the app over one odd file
            msg = f"Captions couldn't be made: {e}"
        for f in (job.live, job.live.with_suffix(".tmp")):
            try:
                f.unlink(missing_ok=True)
            except OSError:  # open in the player for a moment; sweep() gets it later
                pass
        self._emit(self._ended, job, srt, msg)

    def _on_report(self, job, kind, value):
        if job is not self.job:
            return
        if kind == "progress":
            self.progress.emit(job.req, value)
        else:
            self.updated.emit(job.req, job.req.live)

    def _on_ended(self, job, srt, msg):
        if job is not self.job:
            return
        self.job = None
        self.finished.emit(job.req, srt, msg)
