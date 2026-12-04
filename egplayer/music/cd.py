"""Audio CDs: what's on one, reading it, playing it and copying it to files. No Qt in here: the music page, the Copy CD window
(cd_window.py) and the tests use it.

A disc is read through Windows' own CD driver, sector by sector (2,352 bytes, 588 stereo samples each), never decrypted (audio CDs
have nothing to decrypt). Every drive reads a few samples early or late, its read offset; copies are corrected for it, so a copy
is the disc as it was made. Copying reads every part of the disc twice, with the drive's cache emptied between, and again where the
two readings differ, until a version comes up twice; what never does is named in the report.

A copy is checked against the CUETools database (CTDB), whose contents are public domain: the disc's table of contents goes to
db.cue.tools, and back come the checksums of the copies other people made of the same disc. AccurateRip isn't used: it lets in only
programs it has agreed to. Off until switched on, like every online lookup.

Playing a CD reads each track into a cache file first, at the drive's full speed (a few seconds a track), and the next ones while
this one plays."""
from __future__ import annotations

import base64
import ctypes
import hashlib
import os
import struct
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from ctypes import wintypes
from dataclasses import dataclass, field

SECTOR = 2352
SAMPLES = 588            # stereo samples in a sector
RATE = 44100
GAP = 11400              # sectors between the last audio track and a data session (CD Extra)
CHUNK = 26               # sectors read at once (under 64 KB, which every driver takes)
CTDB = "https://db.cue.tools"
EDGE = 10 * SAMPLES      # CTDB leaves out 10 sectors at either end of a disc, where drives with an offset can't read
SPAN = EDGE - 1          # offsets looked through, either way, to find the one a copy was made with


class CdError(Exception):
    """In words for the listener"""


# ---------------------------------------------------------------- what's on a disc
@dataclass
class Track:
    number: int
    start: int                  # sector where it begins (index 1)
    audio: bool = True
    title: str = ""
    artist: str = ""


@dataclass
class Toc:
    tracks: list[Track]
    leadout: int                # sector where the lead-out begins
    album: str = ""             # CD-Text, when the disc has it
    artist: str = ""

    @property
    def audio(self) -> list[Track]:
        return [t for t in self.tracks if t.audio]

    def end(self, t: Track) -> int:
        """The sector after a track's last: the next one's start, before a data track the gap left for it, or the lead-out"""
        later = [u for u in self.tracks if u.start > t.start]
        if not later:
            return self.leadout
        n = later[0]
        return n.start - GAP if not n.audio and t.audio else n.start

    @property
    def first(self) -> int:
        return self.audio[0].start

    @property
    def audio_end(self) -> int:
        return self.end(self.audio[-1])

    def samples(self) -> int:
        """The disc's audio, from the first track to the end of the last, in samples"""
        return (self.audio_end - self.first) * SAMPLES

    def seconds(self, t: Track) -> float:
        return (self.end(t) - t.start) / 75

    def ctdb_toc(self) -> str:
        return ":".join(("" if t.audio else "-") + str(t.start) for t in self.tracks) + f":{self.leadout}"

    def ctdb_id(self) -> str:
        a = self.audio
        s = "".join(f"{t.start - a[0].start:08X}" for t in a[1:]) + f"{self.audio_end - a[0].start:08X}"
        s += "0" * max(0, (100 - len(a)) * 8)
        return _b64(hashlib.sha1(s.encode("ascii")).digest())

    def musicbrainz_id(self) -> str:
        a = self.audio
        last = a[-1].number
        s = f"{1:02X}{last:02X}{self.audio_end + 150:08X}"
        s += "".join(f"{t.start + 150:08X}" for t in self.tracks if t.number <= last)
        s += "0" * ((99 - last) * 8)
        return _b64(hashlib.sha1(s.encode("ascii")).digest())

    def key(self) -> str:
        """Tells discs apart, for the cache"""
        return hashlib.sha1(self.ctdb_toc().encode("ascii")).hexdigest()[:16]


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii").replace("+", ".").replace("/", "_").replace("=", "-")


# ---------------------------------------------------------------- drives, through Windows' CD driver
GENERIC_READ = 0x80000000
SHARE = 3
OPEN_EXISTING = 3
IOCTL_CDROM_READ_TOC = 0x24000
IOCTL_CDROM_READ_TOC_EX = 0x24054
IOCTL_CDROM_RAW_READ = 0x2403E
IOCTL_STORAGE_CHECK_VERIFY2 = 0x2D0800
IOCTL_STORAGE_EJECT_MEDIA = 0x2D4808
CDDA = 2
_k32 = ctypes.WinDLL("kernel32", use_last_error=True) if os.name == "nt" else None
if _k32 is not None:
    _k32.CreateFileW.restype = wintypes.HANDLE
    _k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                 wintypes.HANDLE]
    _k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                     ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]


def drives() -> list[str]:
    """The letters of CD and DVD drives: "E:"."""
    if _k32 is None:
        return []
    bits = _k32.GetLogicalDrives()
    return [f"{chr(65 + i)}:" for i in range(26) if bits >> i & 1 and _k32.GetDriveTypeW(f"{chr(65 + i)}:\\") == 5]


class Drive:
    """A drive, opened for reading sectors. One at a time: Windows lets several in, but they'd fight over the laser."""

    def __init__(self, letter: str):
        self.letter = letter.rstrip("\\").upper()
        self.name = self.letter
        self._h = None
        self._lock = threading.Lock()

    def _handle(self):
        if self._h is None:
            h = _k32.CreateFileW(f"\\\\.\\{self.letter}", GENERIC_READ, SHARE, None, OPEN_EXISTING, 0, None)
            if h in (None, wintypes.HANDLE(-1).value, -1):
                raise CdError(f"the drive {self.letter} can't be opened ({ctypes.get_last_error()})")
            self._h = h
        return self._h

    def close(self):
        with self._lock:
            if self._h is not None:
                _k32.CloseHandle(self._h)
                self._h = None

    def _io(self, code: int, inp: bytes | None, size: int) -> bytes:
        out = ctypes.create_string_buffer(size)
        got = wintypes.DWORD()
        ib = ctypes.create_string_buffer(inp, len(inp)) if inp else None
        ok = _k32.DeviceIoControl(self._handle(), code, ib, len(inp) if inp else 0, out, size, ctypes.byref(got), None)
        if not ok:
            raise CdError(f"the drive said no ({ctypes.get_last_error()})")
        return out.raw[:got.value]

    def has_disc(self) -> bool:
        try:
            with self._lock:
                self._io(IOCTL_STORAGE_CHECK_VERIFY2, None, 0)
            return True
        except CdError:
            return False

    def toc(self) -> Toc:
        with self._lock:
            raw = self._io(IOCTL_CDROM_READ_TOC, None, 804)
        if len(raw) < 12:
            raise CdError("there's no disc in the drive, or it can't be read")
        first, last = raw[2], raw[3]
        tracks, leadout = [], 0
        for i in range(last - first + 2):
            d = raw[4 + 8 * i: 12 + 8 * i]
            if len(d) < 8:
                break
            control, number = d[1] & 0x0F, d[2]
            m, s, f = d[5], d[6], d[7]
            lba = (m * 60 + s) * 75 + f - 150
            if number == 0xAA:
                leadout = lba
            else:
                tracks.append(Track(number, lba, not control & 4))
        if not tracks or not leadout or not any(t.audio for t in tracks):
            raise CdError("this isn't an audio CD")
        toc = Toc(tracks, leadout)
        try:
            read_text(toc, self._cdtext())
        except CdError:
            pass
        return toc

    def _cdtext(self) -> bytes:
        with self._lock:
            return self._io(IOCTL_CDROM_READ_TOC_EX, bytes([5, 0, 0, 0]), 4 + 18 * 2048)

    def read(self, lba: int, count: int) -> bytes:
        """count raw sectors from lba (CHUNK at most at once)"""
        info = struct.pack("<qII", lba * 2048, count, CDDA)
        with self._lock:
            return self._io(IOCTL_CDROM_RAW_READ, info, count * SECTOR)

    def eject(self):
        try:
            with self._lock:
                self._io(IOCTL_STORAGE_EJECT_MEDIA, None, 0)
        except CdError:
            pass
        self.close()


def read_text(toc: Toc, raw: bytes):
    """CD-Text (block 0, the first language): the album's and tracks' titles and performers"""
    packs = raw[4:]
    text: dict[int, bytearray] = {0x80: bytearray(), 0x81: bytearray()}
    begin: dict[int, int] = {}
    double = False
    for i in range(0, len(packs) - 17, 18):
        p = packs[i:i + 18]
        kind, trk, block = p[0], p[1] & 0x7F, (p[3] >> 4) & 7
        if block == 0 and p[3] & 0x80:
            double = True                 # two bytes a letter (Japanese): left out
        if kind in text and block == 0:
            begin.setdefault(kind, trk)
            text[kind] += p[4:16]
    if double:
        return
    by_number = {t.number: t for t in toc.tracks}
    for kind, data in text.items():
        if not data:
            continue
        parts = bytes(data).split(b"\0")
        n, before = begin.get(kind, 0), ""
        for part in parts:
            s = before if part == b"\t" else part.decode("latin-1").strip()
            before = s
            if n == 0:
                if kind == 0x80:
                    toc.album = s
                else:
                    toc.artist = s
            elif n in by_number:
                if kind == 0x80:
                    by_number[n].title = s
                else:
                    by_number[n].artist = s
            n += 1
            if n > 99:
                break


class Image:
    """A pretend drive for tests: raw sectors from a file (2,352 bytes each, from sector 0), a read offset of its own, and places
    that read wrongly now and then, as scratches do."""

    def __init__(self, path: str, toc: Toc, offset: int = 0, faults: dict[int, float] | None = None, seed: int = 1):
        import random
        self.path, self._toc, self.offset = path, toc, offset
        self.faults = faults or {}
        self.name = "Pretend drive"
        self._rand = random.Random(seed)
        self._f = open(path, "rb")
        self.reads = 0
        self._lock = threading.Lock()

    def toc(self) -> Toc:
        return self._toc

    def has_disc(self) -> bool:
        return True

    def read(self, lba: int, count: int) -> bytes:
        """As a drive with this read offset would: sample j of what it gives is the disc's sample j - offset"""
        with self._lock:
            self.reads += count
            first = lba * SAMPLES - self.offset
            n = count * SAMPLES
            lo, hi = max(0, first), min(self._toc.leadout * SAMPLES, first + n)
            data = bytearray(n * 4)
            if hi > lo:
                self._f.seek(lo * 4)
                data[(lo - first) * 4:(hi - first) * 4] = self._f.read((hi - lo) * 4)
            for s in range(lba, lba + count):
                p = self.faults.get(s)
                if p and self._rand.random() < p:
                    at = (s - lba) * SECTOR + self._rand.randrange(SECTOR)
                    data[at] ^= 1 + self._rand.randrange(255)
            return bytes(data)

    def close(self):
        self._f.close()

    def eject(self):
        pass


# ---------------------------------------------------------------- reading
class Reader:
    """Samples off a drive, corrected for its read offset: sample i of what's read is the disc's sample i. Where the drive can't
    reach (before the first sector, past the lead-out) it's silence, as every ripper does it."""

    def __init__(self, drive, toc: Toc, offset: int = 0, secure: bool = False, cancel=lambda: False):
        self.drive, self.toc, self.offset, self.secure, self.cancel = drive, toc, offset, secure, cancel
        self.unsure: list[int] = []     # sectors where no reading came up twice
        self.differed = 0               # sectors read more than twice

    def _raw(self, lba: int, count: int) -> bytes:
        out = bytearray()
        while count > 0:
            n = min(CHUNK, count)
            for tries in range(3):
                try:
                    out += self.drive.read(lba, n)
                    break
                except CdError:
                    if tries == 2:
                        out += bytes(n * SECTOR)       # a part the drive won't give at all: silence, and said
                        self.unsure.extend(range(lba, lba + n))
                    time.sleep(0.05)
            lba += n
            count -= n
        return bytes(out)

    def _flush(self, lba: int):
        """Reads somewhere far away, so the drive's cache holds nothing of what's read next"""
        far = lba + 15000 if lba + 15000 < self.toc.leadout - 2000 else max(0, lba - 15000)
        try:
            for k in range(0, 800, CHUNK):
                self.drive.read(far + k, min(CHUNK, 800 - k))
        except CdError:
            pass

    def sectors(self, lba: int, count: int) -> bytes:
        """count sectors from lba, as read: once, or securely"""
        lo, hi = max(0, lba), min(self.toc.leadout, lba + count)
        if hi <= lo:
            return bytes(count * SECTOR)
        if not self.secure:
            body = self._raw(lo, hi - lo)
        else:
            body = self._secure(lo, hi - lo)
        return bytes((lo - lba) * SECTOR) + body + bytes((lba + count - hi) * SECTOR)

    def _secure(self, lba: int, count: int) -> bytes:
        """Read twice, the cache emptied between; where they differ, rounds of reading those sectors again (the cache emptied before
        each round) until a version has come up twice"""
        first = self._raw(lba, count)
        self._flush(lba)
        second = self._raw(lba, count)
        if first == second:
            return first
        out = bytearray(first)
        seen: dict[int, dict[bytes, int]] = {}
        for s in range(count):
            a, b = first[s * SECTOR:(s + 1) * SECTOR], second[s * SECTOR:(s + 1) * SECTOR]
            if a != b:
                seen[s] = {a: 1, b: 1}
        pending = list(seen)
        self.differed += len(pending)
        for _ in range(14):
            if not pending or self.cancel():
                break
            self._flush(lba)
            left = []
            for s in pending:
                c = self._raw(lba + s, 1)
                seen[s][c] = seen[s].get(c, 0) + 1
                if seen[s][c] >= 2:
                    out[s * SECTOR:(s + 1) * SECTOR] = c
                else:
                    left.append(s)
            pending = left
        for s in pending:
            out[s * SECTOR:(s + 1) * SECTOR] = max(seen[s], key=seen[s].get)
            self.unsure.append(lba + s)
        return bytes(out)

    def samples(self, a: int, b: int) -> bytes:
        """The disc's samples a to b (absolute, from sector 0), corrected for the offset"""
        ra, rb = a + self.offset, b + self.offset
        s0 = ra // SAMPLES
        s1 = -(-rb // SAMPLES)
        raw = self.sectors(s0, s1 - s0)
        k = (ra - s0 * SAMPLES) * 4
        return raw[k:k + (b - a) * 4]


# ---------------------------------------------------------------- CTDB's checksums
POLY = 0xEDB88320


def _multmodp(a: int, b: int) -> int:
    m, p = 1 << 31, 0
    while True:
        if a & m:
            p ^= b
            if not a & (m - 1):
                break
        m >>= 1
        b = (b >> 1) ^ POLY if b & 1 else b >> 1
    return p


_X2N = [1 << 30]
for _ in range(31):
    _X2N.append(_multmodp(_X2N[-1], _X2N[-1]))


def _x2nmodp(n: int, k: int) -> int:
    p = 1 << 31
    while n:
        if n & 1:
            p = _multmodp(_X2N[k & 31], p)
        n >>= 1
        k += 1
    return p


class _Shift:
    """crc ↦ the crc it's worth after n more bytes, made into four tables: crc(Y) = crc(XY) ^ shift(crc(X)) for len(Y) = n"""

    def __init__(self, n: int):
        op = _x2nmodp(n, 3)
        self.t = [[_multmodp(op, b << (8 * k)) for b in range(256)] for k in range(4)]

    def __call__(self, c: int) -> int:
        t = self.t
        return t[0][c & 255] ^ t[1][(c >> 8) & 255] ^ t[2][(c >> 16) & 255] ^ t[3][c >> 24]


class Sums:
    """CRC-32 over the disc's audio as it's read, kept at every sample near where CTDB's windows begin and end, so the checksum of
    every window, moved by any offset within SPAN, is known afterwards. Positions count from the first track's start."""

    def __init__(self, toc: Toc):
        self.toc = toc
        self.length = toc.samples()
        self.suffix = EDGE + self.length % EDGE    # CTDB's window ends here before the end, so it's a number of 10-sector strides
        base = toc.first
        self.bounds = sorted({EDGE, self.length - self.suffix} | {(t.start - base) * SAMPLES for t in toc.audio[1:]})
        self.marks: dict[int, int] = {}
        self._want = sorted({p for b in self.bounds for p in range(max(0, b - SPAN - 1), min(self.length, b + SPAN + 1) + 1)})
        self._wi = 0
        self.at, self.crc = 0, 0
        if self._want and self._want[0] == 0:
            self.marks[0] = 0
            self._wi = 1

    def feed(self, data: bytes):
        """The next samples, in order"""
        n = len(data) // 4
        i, end, want = 0, self.at + n, self._want
        while self._wi < len(want) and want[self._wi] <= end:
            p = want[self._wi]
            k = (p - self.at) * 4
            self.crc = zlib.crc32(data[i:k], self.crc)
            i = k
            self.marks[p] = self.crc
            self._wi += 1
        self.crc = zlib.crc32(data[i:], self.crc)
        self.at = end

    def window(self, a: int, b: int, offset: int = 0, shift: _Shift | None = None) -> int | None:
        """CRC-32 of samples a..b, each moved by offset; None where it isn't known"""
        ca, cb = self.marks.get(a + offset), self.marks.get(b + offset)
        if ca is None or cb is None:
            return None
        return cb ^ (shift or _Shift((b - a) * 4))(ca)

    def disc(self, offset: int = 0) -> int | None:
        return self.window(EDGE, self.length - self.suffix, offset)

    def find(self, crcs: set[int]) -> int | None:
        """The offset, nearest 0 first, at which the whole disc's checksum is one of crcs"""
        a, b = EDGE, self.length - self.suffix
        sh = _Shift((b - a) * 4)
        for k in range(SPAN + 1):
            for o in ((0,) if k == 0 else (k, -k)):
                c = self.window(a, b, o, sh)
                if c is not None and c in crcs:
                    return o
        return None

    def tracks(self, offset: int = 0) -> list[int | None]:
        """Each track's checksum as CTDB has them: the first without its first 10 sectors, the last without the disc's end"""
        base = self.toc.first
        a = self.toc.audio
        out = []
        for i, t in enumerate(a):
            s = EDGE if i == 0 else (t.start - base) * SAMPLES
            e = self.length - self.suffix if i == len(a) - 1 else (a[i + 1].start - base) * SAMPLES
            out.append(self.window(s, e, offset))
        return out


# ---------------------------------------------------------------- the CUETools database
@dataclass
class Entry:
    crc: int
    confidence: int
    toc: str
    tracks: list[int] = field(default_factory=list)


@dataclass
class Meta:
    source: str
    id: str
    artist: str = ""
    album: str = ""
    year: str = ""
    genre: str = ""
    tracks: list[tuple[str, str]] = field(default_factory=list)     # (title, artist)
    disc: int = 0
    discs: int = 0


@dataclass
class Answer:
    entries: list[Entry] = field(default_factory=list)
    meta: list[Meta] = field(default_factory=list)


def parse_ctdb(text: bytes) -> Answer:
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise CdError("the CUETools database answered with something Lyrelight can't read") from e
    ns = lambda tag: tag.split("}")[-1]     # noqa: E731
    out = Answer()
    for el in root:
        if ns(el.tag) == "entry" and el.get("toc"):
            tr = [int(x, 16) for x in (el.get("trackcrcs") or "").split()]
            out.entries.append(Entry(int(el.get("crc32") or "0", 16), int(el.get("confidence") or 0), el.get("toc") or "", tr))
        elif ns(el.tag) == "metadata":
            m = Meta(el.get("source") or "", el.get("id") or "", el.get("artist") or "", el.get("album") or "", el.get("year") or "",
                     el.get("genre") or "", disc=int(el.get("discnumber") or 0), discs=int(el.get("disccount") or 0))
            m.tracks = [(t.get("name") or "", t.get("artist") or "") for t in el if ns(t.tag) == "track"]
            out.meta.append(m)
    return out


def lookup(toc: Toc, agent: str, base: str = CTDB, timeout: float = 20) -> Answer:
    """What CTDB knows of this disc: what goes out is the table of contents, nothing else"""
    q = urllib.parse.urlencode({"version": 3, "ctdb": 1, "fuzzy": 1, "metadata": "fast", "toc": toc.ctdb_toc()})
    req = urllib.request.Request(f"{base}/lookup2.php?{q}", headers={"User-Agent": agent})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return parse_ctdb(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return Answer()
        raise CdError(f"the CUETools database didn't answer ({e.code})") from e
    except (OSError, ValueError) as e:
        raise CdError("the CUETools database couldn't be reached") from e


@dataclass
class Verdict:
    """How a copy compares with CTDB's"""
    found: bool                     # the disc is in the database
    offset: int | None = None       # the offset the copy matches at (0: as copied); None: no match
    confidence: int = 0             # how many copies are the same
    total: int = 0                  # how many there are of this disc
    tracks: list[bool | None] = field(default_factory=list)   # each track: the same as a copy in the database, or not (None: unknown)

    def words(self) -> str:
        if not self.found:
            return "This disc isn't in the CUETools database yet, so the copy can't be compared."
        if self.offset is None:
            bad = [i + 1 for i, ok in enumerate(self.tracks) if ok is False]
            return (f"Not the same as the copies in the CUETools database ({self.total}): " +
                    (f"tracks {', '.join(map(str, bad))} differ." if bad else "the disc may be damaged, or another pressing."))
        same = f"The same as {self.confidence} of {self.total} copies in the CUETools database"
        if self.offset:
            return same + f", moved by {self.offset:+d} samples: the drive's read offset is probably {self.offset:+d} from what's set."
        return same + "."


def verdict(sums: Sums, answer: Answer, toc: Toc) -> Verdict:
    mine = [e for e in answer.entries if e.toc == toc.ctdb_toc()]
    v = Verdict(bool(mine), total=sum(e.confidence for e in mine))
    if not mine:
        return v
    o = sums.find({e.crc for e in mine})
    v.offset = o
    if o is not None:
        v.confidence = sum(e.confidence for e in mine if e.crc == sums.disc(o))
    got = sums.tracks(o or 0)
    v.tracks = []
    for i, c in enumerate(got):
        known = [e.tracks[i] for e in mine if len(e.tracks) == len(got)]
        v.tracks.append(None if c is None or not known else c in known)
    return v


# ---------------------------------------------------------------- playing: tracks read into a cache
def wav_header(frames: int) -> bytes:
    data = frames * 4
    return (b"RIFF" + struct.pack("<I", 36 + data) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 2, RATE, RATE * 4, 4, 16) +
            b"data" + struct.pack("<I", data))


class Cache:
    """Each track of the disc in a WAV file of its own under folder, read at full speed, the one wanted first and then those after
    it. ready(number, path) is called from the reading thread when a track is whole; failed(number, why) when it can't be read."""

    def __init__(self, drive, toc: Toc, folder: str, offset: int = 0, ready=lambda n, p: None, failed=lambda n, why: None):
        self.drive, self.toc, self.offset = drive, toc, offset
        self.folder = os.path.join(folder, toc.key())
        os.makedirs(self.folder, exist_ok=True)
        self.ready, self.failed = ready, failed
        self._want: list[int] = []
        self._cv = threading.Condition()
        self._stop = False
        self.reading = 0
        self._t = threading.Thread(target=self._work, daemon=True, name="cd-cache")
        self._t.start()

    def path(self, number: int) -> str:
        return os.path.join(self.folder, f"track{number:02d}.wav")

    def has(self, number: int) -> bool:
        return os.path.exists(self.path(number))

    def want(self, number: int):
        """This track first, then the ones after it"""
        nums = [t.number for t in self.toc.audio]
        if number not in nums:
            return
        i = nums.index(number)
        with self._cv:
            self._want = [n for n in nums[i:] + nums[:i] if not self.has(n)]
            self._cv.notify()

    def stop(self):
        with self._cv:
            self._stop = True
            self._cv.notify()
        self._t.join(5)

    def _work(self):
        reader = Reader(self.drive, self.toc, self.offset, cancel=lambda: self._stop)
        while True:
            with self._cv:
                while not self._want and not self._stop:
                    self._cv.wait()
                if self._stop:
                    return
                n = self._want.pop(0)
            if self.has(n):
                continue
            t = next(x for x in self.toc.audio if x.number == n)
            try:
                self._read(reader, t)
                self.ready(n, self.path(n))
            except (CdError, OSError) as e:
                self.failed(n, str(e))

    def _read(self, reader: Reader, t: Track):
        self.reading = t.number
        a, b = t.start * SAMPLES, self.toc.end(t) * SAMPLES
        part = self.path(t.number) + ".part"
        with open(part, "wb") as f:
            f.write(wav_header(b - a))
            step = CHUNK * 8 * SAMPLES
            for x in range(a, b, step):
                if self._stop:
                    raise CdError("stopped")
                f.write(reader.samples(x, min(b, x + step)))
        os.replace(part, self.path(t.number))
        self.reading = 0


# ---------------------------------------------------------------- copying
@dataclass
class Copied:
    track: Track
    path: str = ""
    error: str = ""
    seconds: float = 0.0
    unsure: list[int] = field(default_factory=list)
    differed: int = 0
    crc: int = 0                  # CRC-32 of the track's samples, as copied
    same: bool | None = None      # as a copy in CTDB, when it was asked


@dataclass
class Report:
    toc: Toc
    drive: str
    offset: int
    secure: bool
    tracks: list[Copied] = field(default_factory=list)
    verdict: Verdict | None = None
    asked: str = ""               # what went wrong asking CTDB, if it did
    began: float = 0.0
    took: float = 0.0
    cue: str = ""
    log: str = ""


def copy(drive, toc: Toc, numbers: list[int], fmt: str, folder: str, pattern: str, fields_for, offset: int = 0, secure: bool = True,
         ask=None, quality: str = "", progress=lambda done, total, text: None, cancel=lambda: False) -> Report:
    """The tracks numbered into files under folder, named by pattern (convert.name_for's tokens), with tags from
    fields_for(track) -> tagwrite's fields. The disc is read in order from its first track to the last chosen, so CTDB's checksums
    can be worked out; ask(toc) -> Answer is called afterwards if it's given (online)."""
    from . import convert as cv
    rep = Report(toc, getattr(drive, "name", ""), offset, secure, began=time.time())
    reader = Reader(drive, toc, offset, secure, cancel)
    sums = Sums(toc)
    audio = toc.audio
    last = max([i for i, t in enumerate(audio) if t.number in numbers] + [-1])
    total = sum(toc.end(t) - t.start for t in audio[:last + 1]) or 1
    done = 0
    taken: set = set()
    for i, t in enumerate(audio[:last + 1]):
        if cancel():
            break
        keep = t.number in numbers
        c = Copied(t, seconds=toc.seconds(t))
        a, b = t.start * SAMPLES, toc.end(t) * SAMPLES
        u0, d0 = len(reader.unsure), reader.differed
        wav = None
        if keep:
            fields = fields_for(t)
            src = cv.Source(f"Track {t.number:02d}", t.number, fields=fields)
            c.path = cv.target(src, fmt, folder, pattern, taken)
            os.makedirs(os.path.dirname(c.path), exist_ok=True)
            wav = c.path + ".lyrelight-cd.wav"
            out = open(wav, "wb")
            out.write(wav_header(b - a))
        crc = 0
        step = (1800 if secure else CHUNK * 10) * SAMPLES     # secure: about 4 MB at once, more than a drive's cache holds
        try:
            for x in range(a, b, step):
                if cancel():
                    raise CdError("stopped")
                data = reader.samples(x, min(b, x + step))
                sums.feed(data)
                crc = zlib.crc32(data, crc)
                if wav:
                    out.write(data)
                done += (min(b, x + step) - x) // SAMPLES
                progress(done, total, f"Track {t.number}" + ("" if keep else " (read for the check only)"))
        except CdError as e:
            c.error = str(e)
        finally:
            if wav:
                out.close()
        c.crc = crc
        c.unsure = reader.unsure[u0:]
        c.differed = reader.differed - d0
        if keep and not c.error:
            job = cv.convert(cv.Job(cv.Source(wav, fields=fields_for(t)), c.path, fmt, quality), cancel)
            c.error = job.error
        if wav and os.path.exists(wav):
            os.remove(wav)
        if keep:
            rep.tracks.append(c)
    whole = last == len(audio) - 1 and sums.at == sums.length and not cancel()
    if ask is not None and not cancel() and rep.tracks:
        try:
            answer = ask(toc)
            if whole:
                rep.verdict = verdict(sums, answer, toc)
                for c in rep.tracks:
                    k = [t.number for t in audio].index(c.track.number)
                    c.same = rep.verdict.tracks[k] if k < len(rep.verdict.tracks) else None
            else:
                rep.verdict = _partial(sums, answer, toc, rep)
        except CdError as e:
            rep.asked = str(e)
    rep.took = time.time() - rep.began
    rep.cue = cue_sheet(toc, rep, fields_for)
    rep.log = log_text(rep)
    return rep


def _partial(sums: Sums, answer: Answer, toc: Toc, rep: Report) -> Verdict:
    """Not the whole disc read: only the tracks can be compared, those whose checksums are known (as copied, with no offset)"""
    mine = [e for e in answer.entries if e.toc == toc.ctdb_toc()]
    v = Verdict(bool(mine), total=sum(e.confidence for e in mine))
    got = sums.tracks(0)
    v.tracks = [None if c is None else c in [e.tracks[i] for e in mine if len(e.tracks) == len(got)] or None for i, c in enumerate(got)]
    nums = [t.number for t in toc.audio]
    for c in rep.tracks:
        k = nums.index(c.track.number)
        c.same = v.tracks[k] if k < len(v.tracks) and v.tracks[k] else None
    if any(v.tracks):
        v.offset = 0
        v.confidence = max(e.confidence for e in mine)
    return v


def _msf(sectors: int) -> str:
    return f"{sectors // 4500:02d}:{sectors // 75 % 60:02d}:{sectors % 75:02d}"


def cue_sheet(toc: Toc, rep: Report, fields_for) -> str:
    """A CUE sheet for the files made, gaps kept at the end of the track before, as they're read"""
    first = fields_for(toc.audio[0]) if toc.audio else {}
    lines = []
    if first.get("albumartist") or first.get("artist"):
        lines.append(f'PERFORMER "{first.get("albumartist") or first.get("artist")}"')
    if first.get("album"):
        lines.append(f'TITLE "{first.get("album")}"')
    for c in rep.tracks:
        if c.error or not c.path:
            continue
        f = fields_for(c.track)
        lines.append(f'FILE "{os.path.basename(c.path)}" WAVE')
        lines.append(f"  TRACK {c.track.number:02d} AUDIO")
        if f.get("title"):
            lines.append(f'    TITLE "{f["title"]}"')
        if f.get("artist"):
            lines.append(f'    PERFORMER "{f["artist"]}"')
        lines.append("    INDEX 01 00:00:00")
    return "\n".join(lines) + "\n"


def log_text(rep: Report) -> str:
    from ..version import __version__
    toc = rep.toc
    out = [f"Copied by Lyrelight {__version__} on {time.strftime('%Y-%m-%d %H:%M', time.localtime(rep.began))}",
           f"Drive: {rep.drive}    Read offset: {rep.offset:+d} samples    "
           f"Reading: {'secure (every part twice, and again where they differ)' if rep.secure else 'once'}",
           f"Disc: {len(toc.audio)} audio tracks, {toc.samples() / RATE / 60:.1f} minutes    CTDB disc ID: {toc.ctdb_id()}    "
           f"MusicBrainz disc ID: {toc.musicbrainz_id()}", "", "Table of contents:"]
    for t in toc.tracks:
        out.append(f"  {t.number:2d}  {'audio' if t.audio else 'data '}  starts {_msf(t.start)} (sector {t.start})" +
                   (f"  ends {_msf(toc.end(t))}" if t.audio else ""))
    out.append(f"  lead-out at sector {toc.leadout}")
    out.append("")
    for c in rep.tracks:
        out.append(f"Track {c.track.number:02d}  {os.path.basename(c.path) if c.path else ''}")
        out.append(f"  CRC-32 {c.crc:08X}" + (f"    {c.differed} sectors read more than twice" if c.differed else "") +
                   (f"    {len(c.unsure)} sectors never read the same twice: {', '.join(map(str, c.unsure[:12]))}" if c.unsure else ""))
        if c.same is not None:
            out.append("  " + ("The same as in the CUETools database" if c.same else "Not as in the CUETools database"))
        if c.error:
            out.append(f"  Not copied: {c.error}")
    out.append("")
    if rep.verdict is not None:
        out.append(rep.verdict.words())
    elif rep.asked:
        out.append(f"Not compared: {rep.asked}")
    else:
        out.append("Not compared with the CUETools database (it's off in Settings → Music).")
    bad = sum(1 for c in rep.tracks if c.error or c.unsure)
    out.append("No errors." if not bad else f"{bad} tracks with problems.")
    out.append(f"Took {rep.took:.0f} s.")
    return "\n".join(out) + "\n"
