"""Converting songs to another format, and splitting the songs of a CUE sheet into files of their own. No Qt in here: the Convert
window (convert_window.py), copying CDs (cd.py) and the tests use it.

Lossless to lossless is exact: the samples are copied as they are, at the same rate and the same number of bits, and each copy can be
checked against what it came from afterwards (both decoded, compared to the sample). Where a format can't hold the samples exactly
(32-bit float in FLAC, say) the song is left out and the reason given, rather than changed quietly. A CUE sheet's songs are cut at
their sample, so the parts join to the whole again. Tags and the cover go along, written by tagwrite.py. Originals are never changed,
moved or removed."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from .. import paths

NO_WINDOW = 0x08000000
FORMATS = {   # key: (name, extension, lossless)
    "flac": ("FLAC", ".flac", True),
    "alac": ("Apple Lossless (ALAC)", ".m4a", True),
    "wavpack": ("WavPack", ".wv", True),
    "wav": ("WAV", ".wav", True),
    "aiff": ("AIFF", ".aiff", True),
    "mp3": ("MP3", ".mp3", False),
    "aac": ("AAC", ".m4a", False),
    "opus": ("Opus", ".opus", False),
    "vorbis": ("Ogg Vorbis", ".ogg", False),
}
QUALITY = {
    "mp3": (("320", "320 kbps"), ("v0", "Variable, best (V0)"), ("v2", "Variable, good (V2)"), ("192", "192 kbps"), ("128", "128 kbps")),
    "aac": (("256", "256 kbps"), ("320", "320 kbps"), ("192", "192 kbps"), ("128", "128 kbps")),
    "opus": (("160", "160 kbps"), ("256", "256 kbps"), ("128", "128 kbps"), ("96", "96 kbps")),
    "vorbis": (("q6", "Quality 6 (about 192 kbps)"), ("q8", "Quality 8 (about 256 kbps)"), ("q4", "Quality 4 (about 128 kbps)")),
}
LOSSLESS_CODECS = ("flac", "alac", "wavpack", "ape", "tta", "tak", "mlp", "truehd") + tuple(f"pcm_{k}" for k in (
    "s16le", "s16be", "s24le", "s24be", "s32le", "s32be", "f32le", "f32be", "f64le", "f64be", "u8", "s8"))
NO = re.compile(r'[<>:"\\|?*\x00-\x1f]')
TOKENS = ("title", "artist", "album", "albumartist", "track", "disc", "year", "genre", "file")


def ffmpeg() -> str:
    return str(paths.bin_dir() / "ffmpeg.exe")


def ffprobe() -> str:
    return str(paths.bin_dir() / "ffprobe.exe")


class ConvertError(Exception):
    """In words for the listener"""


@dataclass
class Source:
    """What's to be converted: a file, or a song of a CUE sheet (begin and finish in seconds; finish 0: to the end)."""
    path: str
    sub: int = 0
    begin: float = 0.0
    finish: float = 0.0
    fields: dict = field(default_factory=dict)    # tagwrite's fields for the new file; empty: the original's own


@dataclass
class Audio:
    codec: str
    rate: int
    channels: int
    kind: str       # "int" or "float"
    bits: int       # 16, 24, 32 (int) or 32, 64 (float)
    seconds: float

    @property
    def lossless(self) -> bool:
        return self.codec in LOSSLESS_CODECS


@dataclass
class Job:
    source: Source
    out: str
    fmt: str
    quality: str = ""
    check: bool = True            # lossless: compared to the original afterwards
    error: str = ""
    checked: bool | None = None   # True: the same to the sample; False: it wasn't (the copy is removed); None: not checked
    note: str = ""


# ---------------------------------------------------------------- what a file holds
def probe(path: str) -> Audio:
    try:
        p = subprocess.run([ffprobe(), "-v", "error", "-select_streams", "a:0", "-show_entries",
                            "stream=codec_name,sample_rate,channels,sample_fmt,bits_per_raw_sample,bits_per_sample:format=duration",
                            "-of", "json", path], capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
        info = json.loads(p.stdout or "{}")
        s = (info.get("streams") or [{}])[0]
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        raise ConvertError("it can't be read") from e
    if not s:
        raise ConvertError("it has no sound in it")
    fmt = str(s.get("sample_fmt") or "")
    raw = int(s.get("bits_per_raw_sample") or 0) or int(s.get("bits_per_sample") or 0)
    if fmt.startswith(("flt", "dbl")):
        kind, bits = "float", 64 if fmt.startswith("dbl") else 32
    else:
        kind = "int"
        bits = {"u8": 8, "s16": 16, "s32": 32, "s64": 64}.get(fmt.rstrip("p"), 16)
        if raw and raw < bits:
            bits = raw
        bits = 16 if bits <= 16 else 24 if bits <= 24 else 32
    try:
        seconds = float((info.get("format") or {}).get("duration") or 0)
    except ValueError:
        seconds = 0.0
    return Audio(str(s.get("codec_name") or ""), int(s.get("sample_rate") or 0), int(s.get("channels") or 0), kind, bits, seconds)


def holds(fmt: str, a: Audio) -> str:
    """'' if `fmt` keeps a's samples exactly, else why not (for a lossless format). Lossy ones are never exact, and that's known."""
    name = FORMATS[fmt][0]
    if not FORMATS[fmt][2]:
        return ""
    if a.codec.startswith("dsd"):
        return "it's DSD, which a lossless PCM format can't hold as it is"
    if a.kind == "float" and fmt in ("flac", "alac", "aiff"):
        return f"its samples are {a.bits}-bit floating point, which {name} can't hold exactly (WavPack and WAV can)"
    if a.kind == "int" and a.bits == 32 and fmt in ("flac", "alac"):
        return f"its samples are 32 bits, more than {name} holds (WavPack, WAV and AIFF can)"
    if a.channels > 8 and fmt in ("flac", "alac"):
        return f"it has {a.channels} channels, more than {name} holds"
    return ""


def _sample_args(fmt: str, a: Audio) -> list[str]:
    """The encoder and sample format that keep a's samples exactly (lossless), or the lossy encoder's settings"""
    if fmt == "flac":
        return ["-c:a", "flac", "-compression_level", "8"] + (["-sample_fmt", "s16"] if a.bits <= 16 else
                                                              ["-sample_fmt", "s32", "-bits_per_raw_sample", "24"])
    if fmt == "alac":
        return ["-c:a", "alac"] + (["-sample_fmt", "s16p"] if a.bits <= 16 else ["-sample_fmt", "s32p", "-bits_per_raw_sample", "24"])
    if fmt == "wavpack":
        if a.kind == "float":
            return ["-c:a", "wavpack", "-sample_fmt", "fltp"] if a.bits == 32 else ["-c:a", "pcm_f64le"]
        return ["-c:a", "wavpack"] + (["-sample_fmt", "s16p"] if a.bits <= 16 else ["-sample_fmt", "s32p", "-bits_per_raw_sample", str(a.bits)])
    if fmt == "wav":
        enc = {("int", 16): "pcm_s16le", ("int", 24): "pcm_s24le", ("int", 32): "pcm_s32le", ("float", 32): "pcm_f32le",
               ("float", 64): "pcm_f64le"}.get((a.kind, a.bits), "pcm_s24le")
        return ["-c:a", enc, "-rf64", "auto"]
    if fmt == "aiff":
        return ["-c:a", {16: "pcm_s16be", 24: "pcm_s24be", 32: "pcm_s32be"}.get(a.bits, "pcm_s24be")]
    return []


def _lossy_args(fmt: str, quality: str, a: Audio) -> list[str]:
    q = quality or QUALITY[fmt][0][0]
    two = ["-ac", "2"] if a.channels > 2 and fmt == "mp3" else []
    if fmt == "mp3":
        return ["-c:a", "libmp3lame"] + (["-q:a", q[1:]] if q.startswith("v") else ["-b:a", f"{q}k"]) + two + ["-id3v2_version", "3"]
    if fmt == "aac":
        return ["-c:a", "aac", "-b:a", f"{q}k", "-movflags", "+faststart"]
    if fmt == "opus":
        return ["-c:a", "libopus", "-b:a", f"{q}k"]
    if fmt == "vorbis":
        return ["-c:a", "libvorbis", "-q:a", q.lstrip("q")]
    raise ConvertError(f"there's no such format as {fmt}")


def _trim(src: Source, rate: int) -> list[str]:
    """A CUE sheet's song, cut to the sample: decoded from the start, so nothing depends on how a format seeks"""
    if not src.begin and not src.finish:
        return []
    a = int(round(src.begin * rate))
    trim = f"atrim=start_sample={a}" + (f":end_sample={int(round(src.finish * rate))}" if src.finish else "")
    return ["-af", trim + ",asetpts=PTS-STARTPTS"]


def _run(args: list[str], cancel, timeout: float = 6 * 3600) -> subprocess.CompletedProcess:
    p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    done = threading.Event()

    def watch():
        while not done.wait(0.2):
            if cancel():
                p.kill()
                return
    threading.Thread(target=watch, daemon=True).start()
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        out, err = p.communicate()
    finally:
        done.set()
    return subprocess.CompletedProcess(args, p.returncode, out, err)


def _said(p: subprocess.CompletedProcess) -> str:
    lines = (p.stderr or b"").decode("utf-8", "replace").strip().splitlines()
    return lines[-1][:200] if lines else "FFmpeg couldn't do it"


# ---------------------------------------------------------------- tags
def fields_of(src: Source) -> dict:
    """The tags the new file gets: the song's own (from the CUE sheet, given), or the original file's"""
    from . import tagwrite
    if src.fields:
        return dict(src.fields)
    try:
        return {k: v for k, v in tagwrite.read(src.path).items() if v not in ("", None, b"")}
    except Exception:
        return {}


def put_tags(path: str, fields: dict) -> str:
    """Writes the fields this kind of file has room for into a new file; '' or what went wrong (the sound is never touched)"""
    from . import tagwrite
    if not fields:
        return ""
    try:
        f = tagwrite._open(path)
        room = tagwrite._tags(f, make=True).fields
        keep = {k: v for k, v in fields.items() if k in room and v not in ("", None, b"")}
        if keep:
            tagwrite._apply(path, None, tagwrite._info(f), keep)
    except Exception as e:  # tags are a courtesy: the copy stays, and says so
        return f"its tags couldn't all be written ({str(e)[:100]})"
    return ""


# ---------------------------------------------------------------- the same to the sample?
def fingerprint(path: str, begin: float = 0.0, finish: float = 0.0, cancel=lambda: False) -> str:
    """The decoded samples' MD5 (as 32-bit integers, or 64-bit floats for float sources), after cutting like _trim"""
    a = probe(path)
    pcm = "pcm_f64le" if a.kind == "float" else "pcm_s32le"
    p = _run([ffmpeg(), "-v", "error", "-nostdin", "-i", path, "-map", "0:a:0", *_trim(Source(path, 0, begin, finish), a.rate),
              "-c:a", pcm, "-f", "md5", "-"], cancel)
    if p.returncode != 0:
        raise ConvertError(_said(p))
    return (p.stdout or b"").decode("ascii", "replace").strip()


def same(job: Job, cancel=lambda: False) -> bool:
    s = job.source
    return fingerprint(s.path, s.begin, s.finish, cancel) == fingerprint(job.out, cancel=cancel)


# ---------------------------------------------------------------- converting
def convert(job: Job, cancel=lambda: False) -> Job:
    """One song into job.out (written beside it first, then named). Sets job.error, job.checked and job.note."""
    src = job.source
    try:
        a = probe(src.path)
        lossless = FORMATS[job.fmt][2]
        check = job.check and lossless
        if lossless and not a.lossless and not a.codec.startswith("dsd"):   # a lossy file into a lossless one: 16 bits, nothing to check
            a = Audio(a.codec, a.rate, a.channels, "int", 16, a.seconds)
            check = False
            job.note = "from a lossy file, so it sounds as that one does, no better"
        why = holds(job.fmt, a)
        if why:
            raise ConvertError(why)
        os.makedirs(os.path.dirname(job.out) or ".", exist_ok=True)
        ext = os.path.splitext(job.out)[1]
        tmp = job.out[:-len(ext)] + ".lyrelight-part" + ext
        enc = _sample_args(job.fmt, a) if lossless else _lossy_args(job.fmt, job.quality, a)
        args = [ffmpeg(), "-v", "error", "-nostdin", "-y", "-i", src.path, "-map", "0:a:0", "-map_metadata", "-1", "-map_chapters", "-1",
                *_trim(src, a.rate), *enc, tmp]
        p = _run(args, cancel)
        if cancel():
            _drop(tmp)
            job.error = "stopped"
            return job
        if p.returncode != 0 or not os.path.exists(tmp):
            _drop(tmp)
            raise ConvertError(_said(p))
        job.note = "; ".join(x for x in (job.note, put_tags(tmp, fields_of(src))) if x)
        if check:
            job.checked = same(Job(src, tmp, job.fmt), cancel)
            if not job.checked:
                _drop(tmp)
                raise ConvertError("the copy wasn't the same as the original, to the sample, so it was removed")
        os.replace(tmp, job.out)
    except ConvertError as e:
        job.error = str(e)
    except OSError as e:
        job.error = e.strerror or str(e)
    return job


def _drop(path: str):
    try:
        os.remove(path)
    except OSError:
        pass


def run(jobs: list[Job], workers: int = 0, progress=lambda done, total, job: None, cancel=lambda: False) -> list[Job]:
    """Every job, a few at a time (each FFmpeg uses a core): progress(done, total, job) after each"""
    workers = workers or max(1, min(8, (os.cpu_count() or 2) // 2))
    done = [0]
    lock = threading.Lock()

    def one(j):
        if cancel():
            j.error = j.error or "stopped"
            return j
        convert(j, cancel)
        with lock:
            done[0] += 1
            progress(done[0], len(jobs), j)
        return j
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(one, jobs))
    return jobs


# ---------------------------------------------------------------- where the copies go
def _values(src: Source, fields: dict) -> dict:
    def num(v):
        m = re.match(r"\s*(\d+)", str(v or ""))
        return int(m.group(1)) if m else 0
    file = os.path.splitext(os.path.basename(src.path))[0]
    t = num(fields.get("track"))
    return {"title": str(fields.get("title") or "") or (f"{file} {src.sub:02d}" if src.sub else file),
            "artist": str(fields.get("artist") or ""), "album": str(fields.get("album") or ""),
            "albumartist": str(fields.get("albumartist") or fields.get("artist") or ""), "track": f"{t:02d}" if t else "",
            "disc": str(num(fields.get("disc")) or ""), "year": str(fields.get("year") or "")[:4], "genre": str(fields.get("genre") or ""),
            "file": file}


def name_for(src: Source, pattern: str, fields: dict | None = None) -> str:
    """The new file's place under the folder, without its extension: the pattern's tokens filled in, "/" making folders"""
    vals = _values(src, fields if fields is not None else fields_of(src))
    parts = []
    for part in pattern.replace("\\", "/").split("/"):
        s = re.sub(r"\{(\w+)\}", lambda m: vals.get(m.group(1), m.group(0)), part)
        s = NO.sub("_", s).replace("/", "_")
        s = re.sub(r"\s+", " ", s).strip(" .")
        s = re.sub(r"^[\s\-–]+|[\s\-–]+$", "", s)
        if s:
            parts.append(s[:120])
    return os.path.join(*parts) if parts else vals["file"]


def target(src: Source, fmt: str, folder: str = "", pattern: str = "", taken: set | None = None) -> str:
    """Where the copy goes: beside the original (folder ''), or under folder by the pattern; never onto a file that's there"""
    ext = FORMATS[fmt][1]
    if folder:
        base = os.path.join(folder, name_for(src, pattern or "{artist} - {title}"))
    elif src.sub:
        base = os.path.join(os.path.dirname(src.path), name_for(src, "{track} {title}"))
    else:
        base = os.path.splitext(src.path)[0]
    taken = taken if taken is not None else set()
    out, k = base + ext, 2
    while (os.path.exists(out) or os.path.normcase(out) in taken
           or os.path.normcase(os.path.abspath(out)) == os.path.normcase(os.path.abspath(src.path))):
        out = f"{base} ({k}){ext}"
        k += 1
    taken.add(os.path.normcase(out))
    return out


# ---------------------------------------------------------------- a CUE sheet's songs, each a file of its own
def cue_fields(song) -> dict:
    """tagwrite's fields for a song of a CUE sheet, from the library's row or tags.Song"""
    get = lambda k: getattr(song, k, "") or ""   # noqa: E731
    out = {"title": get("title"), "artist": get("artist"), "album": get("album"), "albumartist": get("album_artist") or get("albumartist"),
           "track": str(get("track") or ""), "disc": str(get("disc") or ""), "year": str(get("year") or ""), "genre": get("genre"),
           "composer": get("composer")}
    return {k: v for k, v in out.items() if v and v != "0"}


def split_jobs(songs, fmt: str = "flac", folder: str = "", pattern: str = "{track} {title}", quality: str = "") -> list[Job]:
    """One job for each song of a CUE sheet (rows or tags.Song with path, sub, begin, finish), cut at its samples"""
    taken: set = set()
    jobs = []
    for s in sorted(songs, key=lambda s: (getattr(s, "path", ""), getattr(s, "begin", 0.0) or 0.0)):
        src = Source(s.path, int(getattr(s, "sub", 0) or 0), float(getattr(s, "begin", 0.0) or 0.0), float(getattr(s, "finish", 0.0) or
                                                                                                         getattr(s, "end", 0.0) or 0.0),
                     cue_fields(s))
        where = folder or os.path.dirname(s.path)
        jobs.append(Job(src, target(src, fmt, where, pattern, taken), fmt, quality))
    return jobs


def md5_of(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()
