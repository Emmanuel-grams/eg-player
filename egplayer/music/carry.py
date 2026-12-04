"""Copying songs to a phone, a USB stick, an SD card or any folder: as they are, or converted where the other end can't play them
(convert.py does that). No Qt in here: the Copy window (carry_window.py) and the tests use it.

- Nothing is copied twice: a record at the other end (.lyrelight-copied.json) says what each file there came from; while the song
  and the way it's copied stay the same, and the file is there at its size, it's left alone.
- Every copy is checked: one copied as it is, read back and compared byte for byte; a converted one, that it plays to its end.
  A copy that fails its check is removed rather than left.
- Only files the record lists are ever removed from there (when asked to), never anything else that's on the device.
- Names keep to what FAT32 and phones allow; a file over 4 GB isn't put on a FAT32 drive.

Phones that connect as MTP (most Android phones) have no drive letter: songs are made ready on this PC first, then handed to
Windows to copy (mtp.py). The record for those is kept on this PC."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import shutil
import string
import subprocess
import time
from dataclasses import dataclass, field

from . import convert as cv

RECORD = ".lyrelight-copied.json"
PART = ".lyrelight-part"
FAT_MOST = 4 * 1024 ** 3 - 1
# what the other end plays: as it is; everything else is converted
PLAYS = {
    "all": ("Everything: copy every song as it is", None),
    "phone": ("A phone: MP3, AAC, FLAC, ALAC, Opus, Vorbis and WAV as they are", {"MP3", "AAC", "FLAC", "ALAC", "Opus", "Vorbis", "WAV"}),
    "car": ("A car or an older player: MP3 and AAC as they are", {"MP3", "AAC"}),
    "mp3": ("MP3 only", {"MP3"}),
}
PATTERN = "{albumartist}/{album}/{track} {title}"
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


@dataclass
class Options:
    plays: str = "phone"            # a key of PLAYS
    fmt: str = "aac"                 # what the others become (convert.FORMATS)
    quality: str = "256"
    shrink: bool = False             # lossless songs become `fmt` too, to take less room
    pattern: str = PATTERN
    playlists: bool = True           # the chosen playlists as .m3u8 files beside the songs
    remove: bool = False             # songs copied here before and not chosen now are removed (only those)


@dataclass
class Song:
    """What's to be copied: a file, or a song of a CUE sheet (sub, begin, finish)"""
    path: str
    sub: int = 0
    begin: float = 0.0
    finish: float = 0.0
    codec: str = ""
    lossless: bool = False
    duration: float = 0.0
    bitrate: int = 0
    fields: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{os.path.normcase(os.path.abspath(self.path))}|{self.sub}"


@dataclass
class Task:
    song: Song
    rel: str                 # under the root, with its extension, "/" between folders
    how: str                 # "copy", or a format of convert.FORMATS
    quality: str = ""
    size: int = 0            # the source's, for "has it changed"
    mtime: float = 0.0
    guess: int = 0           # bytes it'll take there
    state: str = "new"       # new, changed, there (nothing to do), done, failed
    error: str = ""


@dataclass
class Plan:
    root: str
    tasks: list[Task]
    remove: list[str]                    # rel paths to remove (copied here before, not chosen now)
    record: dict
    fat: bool = False
    free: int = -1

    @property
    def todo(self) -> list[Task]:
        return [t for t in self.tasks if t.state in ("new", "changed")]

    @property
    def needed(self) -> int:
        """Bytes more it'll take there"""
        have = {r: v.get("bytes", 0) for r, v in self.record.items()}
        return sum(t.guess - have.get(t.rel, 0) for t in self.todo) - sum(have.get(r, 0) for r in self.remove)

    def words(self) -> str:
        n, there = len(self.todo), sum(t.state == "there" for t in self.tasks)
        out = [f"{n:,} to copy" if n else "Nothing new to copy", f"{there:,} there already" if there else ""]
        if self.remove:
            out.append(f"{len(self.remove):,} to remove")
        need = self.needed
        if n:
            out.append(f"about {size_words(max(0, need))}")
        if self.free >= 0:
            out.append(f"{size_words(self.free)} free")
        return ", ".join(x for x in out if x)


def size_words(n: int) -> str:
    for unit, k in (("GB", 1024 ** 3), ("MB", 1024 ** 2), ("KB", 1024)):
        if n >= k:
            return f"{n / k:,.1f} {unit}"
    return f"{n} bytes"


# ---------------------------------------------------------------- drives
def drives() -> list[tuple[str, str, int, int]]:
    """Removable drives and memory cards: (root, name, free bytes, total bytes)"""
    out = []
    k = ctypes.windll.kernel32
    mask = k.GetLogicalDrives()
    for i, letter in enumerate(string.ascii_uppercase):
        if not mask & (1 << i):
            continue
        root = f"{letter}:\\"
        if k.GetDriveTypeW(root) != 2:            # DRIVE_REMOVABLE
            continue
        name = ctypes.create_unicode_buffer(261)
        fs = ctypes.create_unicode_buffer(261)
        if not k.GetVolumeInformationW(root, name, 261, None, None, None, fs, 261):
            continue                              # no card in it
        try:
            u = shutil.disk_usage(root)
        except OSError:
            continue
        out.append((root, name.value or "USB drive", u.free, u.total))
    return out


def file_system(path: str) -> str:
    """FAT32, exFAT, NTFS…; '' if it can't be told"""
    root = os.path.splitdrive(os.path.abspath(path))[0] + "\\"
    fs = ctypes.create_unicode_buffer(261)
    try:
        if ctypes.windll.kernel32.GetVolumeInformationW(root, None, 0, None, None, None, fs, 261):
            return fs.value
    except OSError:
        pass
    return ""


# ---------------------------------------------------------------- names
def safe(part: str) -> str:
    """One folder's or file's name as FAT32 and phones take it"""
    s = cv.NO.sub("_", part)
    s = re.sub(r"\s+", " ", s).strip(" .")
    if s.split(".")[0].upper() in RESERVED:
        s = "_" + s
    return s[:100].rstrip(" .") or "_"


def rel_for(song: Song, pattern: str, ext: str) -> str:
    base = cv.name_for(cv.Source(song.path, song.sub, song.begin, song.finish, song.fields), pattern, song.fields or None)
    parts = [safe(p) for p in re.split(r"[\\/]+", base) if p]
    return "/".join(parts or ["_"]) + ext


def how_for(song: Song, o: Options) -> tuple[str, str]:
    """("copy", "") or (format, quality)"""
    keep = PLAYS.get(o.plays, PLAYS["phone"])[1]
    playable = keep is None or song.codec in keep
    if song.sub:                                   # a song of a CUE sheet is part of a file: it's cut out
        if playable and song.lossless and not o.shrink:
            return "flac", ""
        return o.fmt, o.quality
    if not playable or (o.shrink and song.lossless):
        if song.lossless and cv.FORMATS[o.fmt][2]:
            return o.fmt, ""
        return o.fmt, o.quality
    return "copy", ""


def _guess(song: Song, how: str, quality: str, size: int) -> int:
    if how == "copy":
        return size
    secs = song.duration or 0.0
    if cv.FORMATS[how][2]:
        return int(size * .6) if not song.sub else int(secs * 1411 * 125 * .6)
    kbps = int(re.sub(r"\D", "", quality) or 0) or {"v0": 245, "v2": 190, "q6": 192, "q8": 256, "q4": 128}.get(quality, 256)
    return int(secs * kbps * 125) + 64 * 1024


# ---------------------------------------------------------------- the record at the other end
def read_record(root: str) -> dict:
    return read_record_file(os.path.join(root, RECORD))


def read_record_file(p: str) -> dict:
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        files = d.get("files", {})
        return files if isinstance(files, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def write_record(root: str, record: dict, p: str = ""):
    """Whole or not at all: written beside, then put in its place"""
    p = p or os.path.join(root, RECORD)
    tmp = p + PART
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"by": "Lyrelight", "files": record}, f, ensure_ascii=False, indent=0)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)
    try:
        ctypes.windll.kernel32.SetFileAttributesW(p, 0x2)     # hidden: it's Lyrelight's, not a song
    except OSError:
        pass


# ---------------------------------------------------------------- planning
def plan(songs: list[Song], root: str, o: Options, phone: str = "") -> Plan:
    """What's to be done. phone: the record's file on this PC, for a phone (root is then where songs are made ready): what's
    there is as the record says, and a song that changed since is left as it is there"""
    record = read_record_file(phone) if phone else read_record(root)
    fs = "" if phone else file_system(root)
    fat = fs.upper().startswith("FAT") and fs.upper() != "EXFAT"
    tasks, taken = [], set()
    by_key = {v.get("from"): r for r, v in record.items()}
    for s in songs:
        try:
            st = os.stat(s.path)
        except OSError:
            t = Task(s, "", "copy", state="failed", error="it isn't there any more")
            tasks.append(t)
            continue
        how, quality = how_for(s, o)
        ext = os.path.splitext(s.path)[1].lower() if how == "copy" else cv.FORMATS[how][1]
        rel = rel_for(s, o.pattern, ext)
        known = by_key.get(s.key)
        if known and known.lower() != rel.lower() and known.lower() not in taken:
            had = record[known]
            if had.get("how") == how and had.get("quality", "") == quality:
                rel = known                       # where it went before (the pattern may have changed): left there
        stem, k = rel[:-len(ext)] if ext else rel, 2
        while rel.lower() in taken or (not phone and rel not in record and os.path.exists(os.path.join(root, *rel.split("/")))):
            rel = f"{stem} ({k}){ext}"            # never onto a file of someone else's
            k += 1
        taken.add(rel.lower())
        t = Task(s, rel, how, quality, st.st_size, st.st_mtime, _guess(s, how, quality, st.st_size))
        had = record.get(rel)
        if phone and had and had.get("from") == s.key:
            t.state = "there"                      # on a phone, it's never replaced
        elif had and had.get("from") == s.key and had.get("size") == st.st_size and abs(had.get("mtime", 0) - st.st_mtime) < 2 \
                and had.get("how") == how and had.get("quality", "") == quality:
            try:
                t.state = "there" if os.path.getsize(os.path.join(root, *rel.split("/"))) == had.get("bytes") else "changed"
            except OSError:
                t.state = "new"
        elif had:
            t.state = "changed"
        if fat and t.state != "there" and t.guess > FAT_MOST:
            t.state, t.error = "failed", "it's larger than 4 GB, which a FAT32 drive can't hold"
        tasks.append(t)
    chosen = {t.rel for t in tasks}
    remove = [r for r in record if r not in chosen] if o.remove and not phone else []
    try:
        free = -1 if phone else shutil.disk_usage(root).free
    except OSError:
        free = -1
    return Plan(root, tasks, remove, record, fat, free)


# ---------------------------------------------------------------- copying
def _sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                return h.hexdigest()
            h.update(b)


def copy_exact(src: str, dst: str, cancel=lambda: False) -> str:
    """src into dst, read back and compared; '' if it's the same, else what went wrong (and nothing is left)"""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + PART
    h = hashlib.sha256()
    try:
        with open(src, "rb") as a, open(tmp, "wb") as b:
            while True:
                if cancel():
                    raise InterruptedError
                chunk = a.read(1 << 20)
                if not chunk:
                    break
                h.update(chunk)
                b.write(chunk)
            b.flush()
            os.fsync(b.fileno())
        if _sha(tmp) != h.hexdigest():
            _drop(tmp)
            return "the copy read back wasn't the same as the song, so it was removed"
        os.replace(tmp, dst)
        return ""
    except InterruptedError:
        _drop(tmp)
        return "stopped"
    except OSError as e:
        _drop(tmp)
        return e.strerror or str(e)


def plays_through(path: str, seconds: float) -> str:
    """'' if the file plays to its end (its length is as expected), else why not"""
    try:
        a = cv.probe(path)
    except cv.ConvertError as e:
        return str(e)
    if seconds > 1 and abs(a.seconds - seconds) > max(1.0, seconds * .01):
        return f"it's {a.seconds:.0f} seconds long, not {seconds:.0f}"
    try:
        p = subprocess.run([cv.ffmpeg(), "-v", "error", "-nostdin", "-i", path, "-map", "0:a:0", "-f", "null", "-"], capture_output=True,
                           timeout=3600, creationflags=cv.NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as e:
        return str(e)
    said = (p.stderr or b"").decode("utf-8", "replace").strip()
    return "" if p.returncode == 0 and not said else (said.splitlines()[0] if said else "it doesn't play")


def _drop(path: str):
    try:
        os.remove(path)
    except OSError:
        pass


def do(task: Task, root: str, cancel=lambda: False) -> Task:
    dst = os.path.join(root, *task.rel.split("/"))
    s = task.song
    if task.how == "copy":
        task.error = copy_exact(s.path, dst, cancel)
    else:
        # a whole file keeps its own tags (its cover too); a CUE sheet's song gets the sheet's
        job = cv.Job(cv.Source(s.path, s.sub, s.begin, s.finish, s.fields if s.sub else {}), dst, task.how, task.quality)
        tmp_dir = os.path.dirname(dst)
        os.makedirs(tmp_dir, exist_ok=True)
        cv.convert(job, cancel)
        task.error = job.error
        if not task.error:
            want = (s.finish - s.begin) if s.sub and s.finish else s.duration
            why = plays_through(dst, want)
            if why:
                _drop(dst)
                task.error = f"the copy didn't play through ({why}), so it was removed"
    task.state = "failed" if task.error else "done"
    return task


def run(p: Plan, progress=lambda done, total, task: None, cancel=lambda: False) -> Plan:
    """The plan, one song after another (a USB stick is slowest written to one file at a time). The record is kept up to date
    as it goes, so a drive pulled out halfway loses nothing but the song being copied."""
    clean_parts(p.root)
    record = dict(p.record)
    for r in p.remove:
        if cancel():
            break
        _drop(os.path.join(p.root, *r.split("/")))
        record.pop(r, None)
        _prune(p.root, r)
    todo = p.todo
    last = time.monotonic()
    for i, t in enumerate(todo):
        if cancel():
            t.error = t.error or "stopped"
            break
        do(t, p.root, cancel)
        if t.state == "done":
            try:
                got = os.path.getsize(os.path.join(p.root, *t.rel.split("/")))
            except OSError:
                got = 0
            record[t.rel] = {"from": t.song.key, "size": t.size, "mtime": t.mtime, "how": t.how, "quality": t.quality, "bytes": got}
        if time.monotonic() - last > 5 or i == len(todo) - 1:
            _save(p.root, record)
            last = time.monotonic()
        progress(i + 1, len(todo), t)
    _save(p.root, record)
    p.record = record
    return p


def _save(root: str, record: dict):
    try:
        write_record(root, record)
    except OSError:
        pass


def _prune(root: str, rel: str):
    """Folders left empty by a removal go too (never the root)"""
    parts = rel.split("/")[:-1]
    while parts:
        d = os.path.join(root, *parts)
        try:
            os.rmdir(d)
        except OSError:
            return
        parts.pop()


def clean_parts(root: str):
    """Pieces of copies a stop or a pulled-out drive left behind (only Lyrelight's)"""
    for d, _, names in os.walk(root):
        for n in names:
            if n.endswith(PART) or PART + "." in n:
                _drop(os.path.join(d, n))


def run_phone(p: Plan, storage: str, folder: str, record_file: str, progress=lambda done, total, task: None,
              cancel=lambda: False) -> Plan:
    """To a phone (mtp.py): what's converted is made in p.root on this PC first, then everything is handed to Windows to copy"""
    from . import mtp
    record = dict(p.record)
    todo = p.todo
    ready: list[tuple[str, str, int, Task]] = []
    for i, t in enumerate(todo):
        if cancel():
            t.error = t.error or "stopped"
            break
        if t.how == "copy":
            ready.append((t.song.path, t.rel, t.size, t))
        else:
            do(t, p.root, cancel)
            if t.state == "done":
                local = os.path.join(p.root, *t.rel.split("/"))
                ready.append((local, t.rel, os.path.getsize(local), t))
        progress(i + 1, len(todo) * 2, t)
    by_rel = {r: t for _, r, _, t in ready}
    sent = [0]

    def told(rel, state, why):
        t = by_rel.get(rel)
        if t is not None:
            sent[0] += 1
            progress(len(todo) + sent[0], len(todo) * 2, t)
    got = mtp.send(storage, folder, [(a, r, n) for a, r, n, _ in ready], told, cancel) if ready else {}
    for _local, rel, n, t in ready:
        why = got.get(rel, "it couldn't be copied")
        t.error, t.state = why, "failed" if why else "done"
        if not why:
            record[rel] = {"from": t.song.key, "size": t.size, "mtime": t.mtime, "how": t.how, "quality": t.quality, "bytes": n}
    try:
        write_record("", record, record_file)
    except OSError:
        pass
    shutil.rmtree(p.root, ignore_errors=True)
    p.record = record
    return p


# ---------------------------------------------------------------- playlists
def write_playlists(root: str, lists: dict[str, list[Song]], tasks: list[Task]) -> list[str]:
    """Each playlist as name.m3u8 at the root, its songs by where they went (relative); the files written"""
    where = {t.song.key: t.rel for t in tasks if t.state in ("done", "there")}
    out = []
    for name, songs in lists.items():
        lines = ["#EXTM3U"]
        for s in songs:
            rel = where.get(s.key)
            if rel:
                title = s.fields.get("title") or os.path.splitext(os.path.basename(s.path))[0]
                artist = s.fields.get("artist") or ""
                lines.append(f"#EXTINF:{round(s.duration or -1)},{artist + ' - ' if artist else ''}{title}")
                lines.append(rel)
        if len(lines) == 1:
            continue
        p = os.path.join(root, safe(name) + ".m3u8")
        try:
            with open(p, "w", encoding="utf-8", newline="\r\n") as f:
                f.write("\n".join(lines) + "\n")
            out.append(p)
        except OSError:
            pass
    return out


def song_of(row) -> Song:
    """A library row as what's copied"""
    f = cv.cue_fields(row)
    return Song(row.path, int(row.sub or 0), float(row.begin or 0.0), float(row.finish or 0.0), str(row.codec or ""),
                bool(row.lossless), float(row.duration or 0.0), int(row.bitrate or 0), f)
