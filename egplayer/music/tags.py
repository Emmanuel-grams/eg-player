"""What's written in a music file: names, cover, loudness, lyrics; CUE sheets and lyrics files beside it. Reads only.

No Qt in here: the scanner's process must start fast, and a file that makes the reader hang or crash must not take the
window with it.
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import unicodedata
from dataclasses import dataclass, field

import mutagen
from mutagen.flac import Picture

from .. import paths

TYPES = ("mp3", "flac", "m4a", "m4b", "aac", "alac", "ogg", "oga", "opus", "wav", "aif", "aiff", "aifc", "ape", "wv", "mpc", "tta", "wma",
         "dsf", "dff", "spx", "tak", "caf", "mka", "ofr", "ac3", "mp2", "amr")
# Sound the tag reader doesn't know but FFmpeg does, and how such a file begins: many of these endings belong to other things, too.
_RIFF = ((0, b"RIFF"), (0, b"RIFX"))
MORE: dict[str, tuple] = {
    # what's left of older and special kinds
    "mp1": (), "mpa": (), "m2a": (), "mpga": (), "m4r": ((4, b"ftyp"),), "mp4a": ((4, b"ftyp"),), "3ga": ((4, b"ftyp"),), "weba": ((0, b"\x1a\x45\xdf\xa3"),),
    "eac3": ((0, b"\x0b\x77"),), "ec3": ((0, b"\x0b\x77"),), "dts": ((0, b"\x7f\xfe\x80\x01"), (0, b"\xfe\x7f\x01\x80"), (0, b"\x1f\xff\xe8\x00"), (0, b"\xff\x1f\x00\xe8"), (0, b"DTSHDHDR"), (0, b"dX% ")),
    "dtshd": ((0, b"DTSHDHDR"),), "thd": ((4, b"\xf8\x72\x6f"),), "truehd": ((4, b"\xf8\x72\x6f"),), "mlp": ((4, b"\xf8\x72\x6f"),), "au": ((0, b".snd"),), "snd": ((0, b".snd"),),
    "voc": ((0, b"Creative Voice File"),), "w64": ((0, b"riff"),), "rf64": ((0, b"RF64"),), "bwf": _RIFF, "wave": _RIFF, "ra": ((0, b".ra\xfd"), (0, b".RMF")), "oma": ((0, b"ea3"), (0, b"EA3")),
    "aa3": ((0, b"ea3"), (0, b"EA3")), "awb": ((0, b"#!AMR-WB"),), "qcp": _RIFF, "shn": ((0, b"ajkg"),), "vqf": ((0, b"TWIN"),), "sph": ((0, b"NIST_1A"),), "iff": ((8, b"8SVX"), (8, b"16SV")), "svx": ((8, b"8SVX"),),
    "8svx": ((8, b"8SVX"),), "pvf": ((0, b"PVF1"),), "qoa": ((0, b"qoaf"),), "osq": ((0, b"OSQ "),), "bonk": ((0, b"\0BONK"),), "aud": (), "sbc": ((0, b"\x9c"),), "gsm": (), "loas": ((0, b"\x56"),), "dss": ((1, b"dss"),),
    # modules of trackers
    "mod": tuple((1080, x) for x in (b"M.K.", b"M!K!", b"M&K!", b"N.T.", b"FLT4", b"FLT8", b"4CHN", b"6CHN", b"8CHN", b"OCTA", b"CD81")), "xm": ((0, b"Extended Module:"),), "it": ((0, b"IMPM"),),
    "s3m": ((44, b"SCRM"),), "mptm": ((0, b"IMPM"), (0, b"tpm.")), "stm": ((20, b"!Scream!"),), "mtm": ((0, b"MTM"),), "med": ((0, b"MMD"),), "669": ((0, b"if"), (0, b"JN")), "umx": ((0, b"\xc1\x83\x2a\x9e"),),
    "ult": ((0, b"MAS_UTrack"),), "far": ((0, b"FAR\xfe"),), "okt": ((0, b"OKTASONG"),), "ptm": ((44, b"PTMF"),), "dbm": ((0, b"DBM0"),), "amf": ((0, b"AMF"), (0, b"ASYLUM")), "psm": ((0, b"PSM "),), "mo3": ((0, b"MO3"),),
    # music and sounds of games
    "spc": ((0, b"SNES-SPC700"),), "nsf": ((0, b"NESM"),), "nsfe": ((0, b"NSFE"),), "gbs": ((0, b"GBS"),), "hes": ((0, b"HESM"),), "kss": ((0, b"KSCC"), (0, b"KSSX")), "sap": ((0, b"SAP"),), "ay": ((0, b"ZXAY"),),
    "vgm": ((0, b"Vgm "),), "vgz": ((0, b"\x1f\x8b"),), "gym": ((0, b"GYMX"),), "adx": ((0, b"\x80\x00"),), "hca": ((0, b"HCA"), (0, b"\xc8\xc3\xc1")), "fsb": ((0, b"FSB"),), "wem": _RIFF, "xwm": _RIFF, "xma": _RIFF,
    "at3": _RIFF, "at9": _RIFF, "binka": ((0, b"1FCB"), (0, b"UEBA"), (0, b"ABEU")), "brstm": ((0, b"RSTM"),), "bcstm": ((0, b"CSTM"),), "bfstm": ((0, b"FSTM"),), "ast": ((0, b"STRM"),), "vag": ((0, b"VAG"),), "xvag": ((0, b"XVAG"),),
    "msf": ((0, b"MSF"),), "acm": ((0, b"\x97\x28\x03"),), "apc": ((0, b"CRYO_APC"),), "genh": ((0, b"GENH"),),
}
TYPES = TYPES + tuple(MORE)
COVERS = ("cover", "folder", "front", "album", "albumart", "albumartsmall", "artwork")
PICTURES = ("jpg", "jpeg", "png", "webp", "bmp", "gif")
LOSSLESS = {"FLAC", "ALAC", "WAV", "AIFF", "APE", "WavPack", "TTA", "DSD", "TAK", "OptimFROG"}
MAX_PICTURE = 24 << 20


@dataclass
class Song:
    path: str = ""
    sub: int = 0                   # the number in a CUE sheet, 0: a whole file
    begin: float = 0.0
    end: float = 0.0               # 0: until the end of the file
    title: str = ""
    artists: list[str] = field(default_factory=list)
    artist: str = ""               # as it's written
    albumartist: str = ""
    album: str = ""
    albumid: str = ""              # MusicBrainz's
    genres: list[str] = field(default_factory=list)
    composer: str = ""
    work: str = ""
    movement: str = ""             # its name
    movement_no: int = 0
    movements: int = 0             # how many the work has
    conductor: str = ""
    lyricist: str = ""
    credits: list[tuple[str, str]] = field(default_factory=list)   # (what they did: "piano", "producer"…, who)
    year: int = 0
    track: int = 0
    tracks: int = 0                # how many the disc has, if the file says
    disc: int = 0
    comp: bool = False
    duration: float = 0.0
    codec: str = ""
    rate: int = 0
    bits: int = 0
    channels: int = 0
    bitrate: int = 0
    gain: float | None = None      # ReplayGain of the song and of the album, dB for -18 LUFS
    peak: float = 0.0
    album_gain: float | None = None
    album_peak: float = 0.0
    bpm: float = 0.0
    key: str = ""
    rating: int = 0
    lyrics: str = ""
    cue: str = ""
    sort: str = ""                 # the artist for sorting
    error: str = ""


def fold(s: str) -> str:
    """For searching and grouping: without case, accents and odd spaces."""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold()
    return " ".join(s.replace("’", "'").split())


_ARTICLES = ("the ", "a ", "an ", "die ", "der ", "das ", "les ", "le ", "la ", "los ", "las ", "el ")


def sort_key(name: str) -> str:
    s = fold(name)
    for a in _ARTICLES[:3]:
        if s.startswith(a) and len(s) > len(a):
            return s[len(a):]
    return s


_FEAT = re.compile(r"\s+(?:feat\.?|ft\.?|featuring)\s+", re.I)


def split_artists(values: list[str]) -> list[str]:
    """Everybody in it. Commas and & stay: they are part of too many names."""
    out: list[str] = []
    for v in values:
        for part in re.split(r"\x00|;|\s+/\s+", v):
            for p in _FEAT.split(part):
                p = p.strip(" ()[]")
                if p and all(fold(p) != fold(o) for o in out):
                    out.append(p)
    return out


def _text(v) -> str:
    return str(v).replace("\x00", "; ").strip()[:2000]


def _list(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, (str, bytes)):
        v = [v]
    out = []
    for x in v:
        if isinstance(x, bytes):
            x = x.decode("utf-8", "replace")
        t = str(x).strip()
        if t:
            out.append(t[:2000])
    return out[:64]


def _number(s) -> int:
    m = re.match(r"\s*(\d{1,5})", str(s))
    return int(m.group(1)) if m else 0


def _year(s) -> int:
    m = re.search(r"(?<!\d)(1[4-9]\d\d|20\d\d|21\d\d)(?!\d)", str(s))
    return int(m.group(1)) if m else 0


def _float(s) -> float | None:
    m = re.search(r"[-+]?\d+(?:[.,]\d+)?", str(s))
    try:
        v = float(m.group(0).replace(",", ".")) if m else None
    except ValueError:
        return None
    return v if v is not None and abs(v) < 100000 else None


_ID3 = {"TIT2": "title", "TPE1": "artist", "TPE2": "albumartist", "TALB": "album", "TCON": "genre", "TCOM": "composer", "TPE3": "conductor",
        "TRCK": "track", "TPOS": "disc", "TDRC": "date", "TYER": "date", "TDOR": "origdate", "TBPM": "bpm", "TKEY": "key", "TCMP": "comp",
        "TSOP": "artistsort", "GRP1": "work", "MVNM": "movement", "MVIN": "movementpair", "TIT1": "grouping", "TEXT": "lyricist", "TPE4": "remixer"}
_TXXX = {"replaygain_track_gain": "rg", "replaygain_track_peak": "rgp", "replaygain_album_gain": "rga", "replaygain_album_peak": "rgap",
         "musicbrainz album id": "albumid", "work": "work", "movementname": "movement", "artists": "artists", "compilation": "comp",
         "initialkey": "key", "album artist": "albumartist", "albumartist": "albumartist", "lyricist": "lyricist", "performer": "performer",
         "arranger": "arranger", "producer": "producer", "engineer": "engineer", "mixer": "mixer", "remixer": "remixer", "writer": "writer",
         "movementnumber": "movementno", "movementtotal": "movements", "totaltracks": "tracks", "tracktotal": "tracks"}
_MP4 = {"\xa9nam": "title", "\xa9ART": "artist", "aART": "albumartist", "\xa9alb": "album", "\xa9gen": "genre", "\xa9wrt": "composer",
        "trkn": "track", "disk": "disc", "\xa9day": "date", "tmpo": "bpm", "cpil": "comp", "soar": "artistsort", "\xa9lyr": "lyrics",
        "\xa9wrk": "work", "\xa9mvn": "movement", "\xa9mvi": "movementno", "\xa9mvc": "movements"}
_PLAIN = {"title": "title", "artist": "artist", "albumartist": "albumartist", "album artist": "albumartist", "album": "album", "genre": "genre",
          "composer": "composer", "conductor": "conductor", "tracknumber": "track", "track": "track", "discnumber": "disc", "disc": "disc",
          "date": "date", "year": "date", "originaldate": "origdate", "bpm": "bpm", "key": "key", "initialkey": "key",
          "compilation": "comp", "artistsort": "artistsort", "lyrics": "lyrics", "unsyncedlyrics": "lyrics", "unsynced lyrics": "lyrics",
          "syncedlyrics": "lyrics", "work": "work", "movement": "movementx", "movementnumber": "movementno", "movementtotal": "movements",
          "movementname": "movement", "artists": "artists", "cuesheet": "cue", "lyricist": "lyricist", "performer": "performer", "arranger": "arranger",
          "producer": "producer", "engineer": "engineer", "mixer": "mixer", "remixer": "remixer", "writer": "writer", "tracktotal": "tracks",
          "totaltracks": "tracks",
          "musicbrainz_albumid": "albumid", "replaygain_track_gain": "rg", "replaygain_track_peak": "rgp", "replaygain_album_gain": "rga",
          "replaygain_album_peak": "rgap", "r128_track_gain": "r128", "r128_album_gain": "r128a", "rating": "rating"}
_ASF = {"title": "title", "author": "artist", "wm/albumartist": "albumartist", "wm/albumtitle": "album", "wm/genre": "genre",
        "wm/composer": "composer", "wm/conductor": "conductor", "wm/tracknumber": "track", "wm/partofset": "disc", "wm/year": "date",
        "wm/beatsperminute": "bpm", "wm/initialkey": "key", "wm/lyrics": "lyrics", "wm/iscompilation": "comp",
        "musicbrainz/album id": "albumid", "replaygain_track_gain": "rg", "replaygain_track_peak": "rgp", "replaygain_album_gain": "rga",
        "replaygain_album_peak": "rgap", "date": "date", "year": "date", "wm/writer": "lyricist", "wm/producer": "producer",
        "wm/modifiedby": "remixer", "wm/contentgroupdescription": "work", "totaltracks": "tracks"}
_INFO = {b"INAM": "title", b"IART": "artist", b"IPRD": "album", b"IGNR": "genre", b"ICRD": "date", b"IPRT": "track", b"ITRK": "track", b"IMUS": "composer"}


def _riff_info(path: str) -> dict[str, list[str]]:
    """The tags a WAV file has of its own."""
    out: dict[str, list[str]] = {}
    try:
        with open(path, "rb") as f:
            if f.read(12)[:4] not in (b"RIFF", b"RF64"):
                return out
            for _ in range(60):
                head = f.read(8)
                if len(head) < 8:
                    break
                size = int.from_bytes(head[4:], "little")
                if head[:4] == b"LIST" and size < 1 << 20:
                    b = f.read(size)
                    at = 4
                    while b[:4] == b"INFO" and at + 8 <= len(b):
                        n = int.from_bytes(b[at + 4:at + 8], "little")
                        name = _INFO.get(b[at:at + 4])
                        text = decode(b[at + 8:at + 8 + n]).split("\0")[0].strip()
                        if name and text:
                            out.setdefault(name, [text[:2000]])
                        at += 8 + n + (n & 1)
                else:
                    f.seek(size + (size & 1), 1)
    except (OSError, OverflowError, ValueError):
        pass
    return out


def _collect(f) -> dict[str, list[str]]:
    """All tags under the same names, whatever kind of file it is."""
    out: dict[str, list[str]] = {}
    t = f.tags
    if t is None:
        return out

    def put(name, values):
        if values and name not in out:
            out[name] = values

    kind = type(t).__name__
    if kind in ("ID3", "_WaveID3", "_IFFID3", "_DSFID3", "_DSDIFFID3") or hasattr(t, "getall"):
        for frame in list(t.values())[:2000]:
            fid = frame.FrameID
            if fid == "TXXX":
                name = _TXXX.get(str(frame.desc).lower())
                if name:
                    put(name, _list(frame.text))
            elif fid == "USLT":
                put("lyrics", _list(frame.text))
            elif fid == "SYLT":
                put("sylt", [sylt_text(frame)])
            elif fid == "UFID" or fid == "APIC":
                continue
            elif fid == "POPM":
                put("popm", [str(frame.rating)])
            elif fid == "TCON":
                put("genre", _list(frame.genres))
            elif fid in ("TMCL", "TIPL"):  # who played what; who produced, arranged, mixed
                out.setdefault("people", []).extend(f"{r}\x01{n}" for r, n in list(frame.people)[:64] if str(n).strip())
            elif fid in _ID3:
                put(_ID3[fid], _list(frame.text))
    elif kind == "MP4Tags":
        for k, v in list(t.items())[:2000]:
            if k in ("trkn", "disk"):
                put(_MP4[k], ["/".join(str(x) for x in v[0][:2])] if v and v[0] else [])
            elif k in _MP4:
                put(_MP4[k], _list(v) if not isinstance(v, bool) else (["1"] if v else []))
            elif k.lower().startswith("----:com.apple.itunes:"):
                name = k.rpartition(":")[2].lower()
                name = _PLAIN.get(name) or _TXXX.get(name)
                if name:
                    put(name, _list(v))
    elif kind == "ASFTags":
        for k in list({k for k, _ in t}):
            name = _ASF.get(k.lower())
            if name:
                put(name, _list(t[k]))
    else:
        for k in list(t.keys())[:2000]:
            name = _PLAIN.get(k.lower())
            if name:
                v = t[k]
                put(name, _list(list(v) if not isinstance(v, (str, bytes)) else v))
    return out


def _total(s) -> int:
    """12 out of "5/12" """
    m = re.match(r"\s*\d{0,5}\s*/\s*(\d{1,5})", str(s))
    return int(m.group(1)) if m else 0


_ROMAN = re.compile(r"^(?=[IVXL])(L?X{0,3})(IX|IV|V?I{0,3})$")


def roman(t: str) -> int:
    """IV → 4, up to 89; 0 if it isn't one"""
    m = _ROMAN.match(t)
    if not m or not t:
        return 0
    v = {"I": 1, "V": 5, "X": 10, "L": 50}
    n = 0
    for a, b in zip(t, t[1:] + " "):
        n += -v[a] if b != " " and v[b] > v[a] else v[a]
    return n


# "Symphony No. 5 in C minor, Op. 67: I. Allegro con brio", as many classical albums name their songs. Settings, Music, Works from titles
WORKS_FROM_TITLES = True
_MOVEMENT = re.compile(r"^(?P<work>.{4,}?):\s+(?P<no>[IVXL]{1,7}|\d{1,2})\.\s+(?P<name>\S.*)$")


def _movements(s: Song, one):
    """The movement's number, how many the work has, its name; from the title when the file says nothing else, if a composer is named."""
    x = one("movementx")       # Vorbis and APE: MOVEMENT is the number (Picard), or the name (some others)
    n, total = _number(one("movementpair")), _total(one("movementpair"))
    if x:
        if re.fullmatch(r"\s*\d{1,3}\s*(/\s*\d{1,3}\s*)?", x):
            n, total = n or _number(x), total or _total(x)
        elif not s.movement:
            s.movement = x
    s.movement_no = _number(one("movementno")) or n
    s.movements = _number(one("movements")) or total
    if WORKS_FROM_TITLES and not s.work and s.composer and not s.movement:
        m = _MOVEMENT.match(s.title)
        if m and (m.group("no").isdigit() or roman(m.group("no"))):
            s.work, s.movement = m.group("work").strip()[:500], m.group("name").strip()[:500]
            s.movement_no = s.movement_no or (int(m.group("no")) if m.group("no").isdigit() else roman(m.group("no")))
    if s.work and s.movement and not s.movement_no:
        m = re.match(r"^([IVXL]{1,7}|\d{1,2})\.\s+\S", s.movement)
        if m:
            s.movement_no = int(m.group(1)) if m.group(1).isdigit() else roman(m.group(1))


ROLES = {"mix": "mixer", "dj-mix": "DJ mixer", "djmixer": "DJ mixer", "": "performer"}


def credits(t: dict[str, list[str]]) -> list[tuple[str, str]]:
    """Who else is named, and what they did: performers with their instruments, arrangers, producers, engineers, mixers, writers."""
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(role: str, name: str):
        role = str(role).strip().lower()[:60]
        role = ROLES.get(role, role)
        for n in split_artists([name]):
            k = (role, fold(n))
            if k not in seen and len(out) < 64:
                seen.add(k)
                out.append((role, n[:200]))
    for p in t.get("people", []):
        role, _, name = p.partition("\x01")
        add(role, name)
    for v in t.get("performer", []):
        for line in str(v).splitlines():
            m = re.match(r"^(.*?)\s*\(([^()]*)\)\s*$", line.strip())   # "Yo-Yo Ma (cello)"
            add(m.group(2), m.group(1)) if m else add("performer", line)
    for role in ("arranger", "producer", "engineer", "mixer", "remixer", "writer"):
        for v in t.get(role, []):
            add(role, v)
    return out


def sylt_text(frame) -> str:
    """Timed lyrics in an ID3 tag, written as an .lrc file has them."""
    if getattr(frame, "format", 2) != 2:
        return ""
    lines = []
    for text, ms in list(frame.text)[:5000]:
        s = ms / 1000
        for i, part in enumerate(str(text).split("\n")):
            if part.strip() or i == 0:
                lines.append(f"[{int(s // 60):02d}:{s % 60:05.2f}]{part.strip()}")
    return "\n".join(lines)


def _codec(f, path: str) -> str:
    name = type(f).__name__
    i = f.info
    if name == "MP4":
        c = str(getattr(i, "codec", "")).lower()
        return "ALAC" if c == "alac" else "AC-3" if c in ("ac-3", "ec-3") else "AAC"
    return {"FLAC": "FLAC", "OggFLAC": "FLAC", "MP3": "MP3", "EasyMP3": "MP3", "OggVorbis": "Vorbis", "OggOpus": "Opus", "OggSpeex": "Speex", "WAVE": "WAV",
            "AIFF": "AIFF", "MonkeysAudio": "APE", "WavPack": "WavPack", "Musepack": "Musepack", "TrueAudio": "TTA", "ASF": "WMA",
            "DSF": "DSD", "DSDIFF": "DSD", "AAC": "AAC", "TAK": "TAK", "OptimFROG": "OptimFROG", "AC3": "AC-3"}.get(name, path.rpartition(".")[2].upper())


def _guess(path: str) -> tuple[str, int]:
    """A title and a number out of the file's name."""
    name = os.path.splitext(os.path.basename(path))[0].replace("_", " ").strip()
    m = re.match(r"^(?:(?:\d{1,2})[-.])?(\d{1,3})(?:\s*[-.)]\s*|\s+)(\S.*)$", name)
    if m and len(m.group(1)) <= 2 or m and m.group(1).startswith("0"):
        return m.group(2).strip(), int(m.group(1))
    return name, 0


def begins_like_sound(path: str) -> bool:
    """False for a file that has one of those endings, but begins like something else."""
    signs = MORE.get(path.rpartition(".")[2].lower())
    if not signs:
        return True
    try:
        with open(path, "rb") as f:
            head = f.read(1100)
    except OSError:
        return False
    return any(head[at:at + len(x)] == x for at, x in signs)


def probe(s: Song) -> bool:
    """Asks FFmpeg what's in a file the tag reader can't tell the length of. Says whether there's sound in it."""
    cmd = [paths.ffprobe_exe(), "-v", "error", "-protocol_whitelist", "file", "-print_format", "json", "-show_entries",
           "stream=codec_name,codec_type,sample_rate,channels,bits_per_raw_sample,bits_per_sample,bit_rate,duration:format=duration,bit_rate,format_name:format_tags", "file:" + s.path]
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=20, creationflags=0x08000000 | 0x00004000)
        d = json.loads(r.stdout.decode("utf-8", "replace") or "{}")
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    st = next((x for x in d.get("streams", []) if x.get("codec_type") == "audio" and x.get("codec_name") not in (None, "unknown")), None)
    if st is None:
        return False
    f = d.get("format", {})

    def num(*values) -> float:
        for v in values:
            try:
                return max(0.0, float(v))
            except (TypeError, ValueError):
                pass
        return 0.0
    s.duration = s.duration or num(st.get("duration"), f.get("duration"))
    s.rate, s.channels = int(num(st.get("sample_rate"))), int(num(st.get("channels")))
    s.bitrate = int(num(st.get("bit_rate"), f.get("bit_rate")))
    c = str(st["codec_name"])
    s.codec = _NAMES.get(c, "PCM" if c.startswith("pcm_") else "ADPCM" if c.startswith("adpcm") else c.upper()[:12])
    how = str(f.get("format_name", ""))
    s.codec = "Module" if "openmpt" in how else "Chip music" if "gme" in how else s.codec
    if c.startswith("pcm_") or s.codec in LOSSLESS:
        s.bits = int(num(st.get("bits_per_raw_sample"), st.get("bits_per_sample")))
    t = {str(k).lower(): str(v) for k, v in (f.get("tags") or {}).items()}
    if not s.artist and (t.get("artist") or t.get("author")):
        s.artist = _text(t.get("artist") or t["author"])
        s.artists = split_artists([s.artist])
    s.album = s.album or _text(t.get("album") or t.get("game") or "")
    if t.get("title", "").strip() and (not s.title or s.title == _guess(s.path)[0]):
        s.title = _text(t["title"])
    s.error = ""
    return True


_NAMES = {"flac": "FLAC", "alac": "ALAC", "mp3": "MP3", "aac": "AAC", "vorbis": "Vorbis", "opus": "Opus", "wmav2": "WMA", "wmav1": "WMA", "wmapro": "WMA", "libopenmpt": "Module",
          "dts": "DTS", "truehd": "TrueHD", "eac3": "E-AC-3", "ac3": "AC-3", "amr_nb": "AMR", "amr_wb": "AMR-WB", "atrac3": "ATRAC3", "atrac3p": "ATRAC3+", "gsm_ms": "GSM"}


def read(path: str) -> Song:
    s = Song(path=path)
    try:
        f = mutagen.File(path)
    except Exception as e:  # whatever a damaged tag can do
        f = None
        s.error = str(e)[:200]
    if f is None:
        s.title, s.track = _guess(path)
        s.codec = path.rpartition(".")[2].upper()
        return s
    i = f.info
    s.duration = max(0.0, float(getattr(i, "length", 0) or 0))
    s.rate = int(getattr(i, "sample_rate", 0) or 0)
    s.channels = int(getattr(i, "channels", 0) or 0)
    s.bitrate = int(getattr(i, "bitrate", 0) or 0)
    s.codec = _codec(f, path)
    s.bits = int(getattr(i, "bits_per_sample", 0) or 0) if s.codec in LOSSLESS else 0
    if s.codec == "Opus":
        s.rate = 48000
    try:
        t = _collect(f)
    except Exception as e:
        t = {}
        s.error = str(e)[:200]
    if s.codec == "WAV":
        t = {**_riff_info(path), **t}
    one = lambda k: _text(t[k][0]) if t.get(k) else ""
    s.title = one("title")
    if not s.title:
        s.title, s.track = _guess(path)
    artists = list(dict.fromkeys(t.get("artist", [])))
    s.artist = _text("; ".join(artists)) if len(artists) > 1 else one("artist")
    s.artists = split_artists(t.get("artists") or artists)
    s.albumartist = _text("; ".join(dict.fromkeys(t.get("albumartist", []))))
    s.album = one("album")
    s.albumid = one("albumid")[:64]
    for g in t.get("genre", []):
        for p in re.split(r"\x00|;|/|,\s", g):
            p = p.strip()
            if p and fold(p) not in [fold(x) for x in s.genres]:
                s.genres.append(p[:80])
    s.genres = s.genres[:12]
    s.composer = _text("; ".join(dict.fromkeys(t.get("composer", []))))
    s.conductor, s.work, s.movement = one("conductor"), one("work"), one("movement")
    s.lyricist = _text("; ".join(dict.fromkeys(t.get("lyricist", []))))
    _movements(s, one)
    s.credits = credits(t)
    s.year = _year(one("date")) or _year(one("origdate"))
    s.track = _number(one("track")) or s.track
    s.tracks = _total(one("track")) or _number(one("tracks"))
    s.disc = _number(one("disc"))
    s.comp = one("comp").lower() in ("1", "true", "yes")
    s.bpm = min(999.0, max(0.0, _float(one("bpm")) or 0.0))
    s.key = one("key")[:12]
    s.sort = one("artistsort")
    s.gain, s.album_gain = _float(one("rg")) if t.get("rg") else None, _float(one("rga")) if t.get("rga") else None
    s.peak, s.album_peak = _float(one("rgp")) or 0.0, _float(one("rgap")) or 0.0
    for k, name in (("r128", "gain"), ("r128a", "album_gain")):  # Opus: in 1/256 dB, for -23 LUFS
        v = _float(one(k)) if t.get(k) else None
        if v is not None and getattr(s, name) is None:
            setattr(s, name, v / 256 + 5)
    for k in ("gain", "album_gain"):
        v = getattr(s, k)
        if v is not None and not -60 <= v <= 60:
            setattr(s, k, None)
    if t.get("popm"):
        r = _number(one("popm"))
        s.rating = 0 if r == 0 else 1 if r < 32 else 2 if r < 96 else 3 if r < 160 else 4 if r < 224 else 5
    elif t.get("rating"):
        r = _number(one("rating"))
        s.rating = r if r <= 5 else min(5, round(r / 20))
    s.lyrics = (t.get("sylt") or [""])[0] or (t.get("lyrics") or [""])[0]
    s.cue = (t.get("cue") or [""])[0]
    if not s.artist and s.albumartist:
        s.artist, s.artists = s.albumartist, split_artists([s.albumartist])
    return s


# ---------------------------------------------------------------------- covers
def picture(path: str) -> bytes | None:
    """The cover inside the file, the front if there are several."""
    try:
        f = mutagen.File(path)
    except Exception:
        return None
    if f is None:
        return None
    found: list[tuple[int, bytes]] = []
    try:
        t = f.tags
        for p in getattr(f, "pictures", None) or []:
            found.append((0 if p.type == 3 else 1, p.data))
        if t is not None and hasattr(t, "getall"):
            for p in t.getall("APIC"):
                found.append((0 if p.type == 3 else 1, p.data))
        elif t is not None and type(t).__name__ == "MP4Tags":
            for p in t.get("covr", []):
                found.append((0, bytes(p)))
        elif t is not None and type(t).__name__ == "ASFTags":
            for p in t.get("WM/Picture", []):
                d = p.value  # kind, length, two texts ended by two zeros, the picture
                k = d.find(b"\0\0\0", 5)
                for start in (b"\xff\xd8\xff", b"\x89PNG"):
                    at = d.find(start, 5)
                    if at > 0:
                        k = at
                        break
                found.append((0 if d[:1] == b"\x03" else 1, d[k:]))
        elif t is not None:
            for b in (t.get("metadata_block_picture") or []):
                p = Picture(base64.b64decode(b))
                found.append((0 if p.type == 3 else 1, p.data))
            for key in ("Cover Art (Front)", "Cover Art (Other)"):
                if key in t:
                    v = bytes(t[key].value)
                    found.append((0 if "Front" in key else 1, v[v.find(b"\0") + 1:]))
    except Exception:
        pass
    found = [x for x in found if x[1] and len(x[1]) <= MAX_PICTURE]
    return min(found, key=lambda x: x[0])[1] if found else None


def folder_picture(folder: str, names: list[str] | None = None) -> str:
    """The picture that belongs to a folder of music, or ""."""
    if names is None:
        try:
            names = os.listdir(folder)
        except OSError:
            return ""
    best, rank = "", 99
    for n in names:
        stem, _, ext = n.lower().rpartition(".")
        if ext in PICTURES:
            r = COVERS.index(stem) if stem in COVERS else 20 if any(stem.startswith(c) for c in COVERS[:3]) else 99
            if r < rank:
                best, rank = os.path.join(folder, n), r
    return best


# ---------------------------------------------------------------------- CUE sheets
def decode(raw: bytes) -> str:
    for mark, enc in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if raw.startswith(mark):
            return raw.decode(enc, "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def _cue_time(s: str) -> float | None:
    m = re.match(r"^(\d{1,4}):(\d{1,2}):(\d{1,2})$", s.strip())
    return int(m.group(1)) * 60 + int(m.group(2)) + int(m.group(3)) / 75 if m else None


def parse_cue(text: str) -> dict:
    """{"album", "artist", "year", "genre", "files": [(name, [{"n", "title", "artist", "at"}])]}"""
    out: dict = {"album": "", "artist": "", "year": 0, "genre": "", "files": []}
    track: dict | None = None
    for line in text.splitlines()[:20000]:
        line = line.strip()
        word, _, rest = line.partition(" ")
        word, rest = word.upper(), rest.strip()
        val = rest[1:rest.rfind('"')] if rest.startswith('"') and rest.count('"') > 1 else rest
        if word == "FILE":
            name = val if rest.startswith('"') else rest.rpartition(" ")[0] or rest
            out["files"].append((name, []))
            track = None
        elif word == "TRACK" and out["files"]:
            track = {"n": _number(rest), "title": "", "artist": "", "at": None} if "AUDIO" in rest.upper() else None
            if track is not None:
                out["files"][-1][1].append(track)
        elif word == "TITLE":
            if track is not None:
                track["title"] = val[:500]
            elif not out["files"] or not out["files"][-1][1]:
                out["album"] = val[:500]
        elif word == "PERFORMER":
            if track is not None:
                track["artist"] = val[:500]
            else:
                out["artist"] = val[:500]
        elif word == "REM":
            k, _, v = rest.partition(" ")
            if k.upper() == "DATE":
                out["year"] = _year(v)
            elif k.upper() == "GENRE":
                out["genre"] = v.strip('" ')[:80]
        elif word == "INDEX" and track is not None and re.match(r"^0*1\s", rest):
            track["at"] = _cue_time(rest.split()[-1])
    out["files"] = [(n, [t for t in ts if t["at"] is not None]) for n, ts in out["files"]]
    return out


def cue_songs(whole: Song, cue: dict, tracks: list[dict]) -> list[Song]:
    """The songs a CUE sheet makes out of one file. Nothing when the sheet doesn't fit."""
    if len(tracks) < 2 or any(b["at"] <= a["at"] for a, b in zip(tracks, tracks[1:])):
        return []
    if whole.duration and tracks[-1]["at"] >= whole.duration:
        return []
    out = []
    for i, t in enumerate(tracks):
        s = Song(**{**whole.__dict__, "artists": list(whole.artists), "genres": list(whole.genres)})
        s.sub, s.begin = i + 1, t["at"]
        s.end = tracks[i + 1]["at"] if i + 1 < len(tracks) else 0.0
        s.duration = (s.end or whole.duration) - s.begin
        s.track = t["n"] or i + 1
        s.title = t["title"] or f"Track {s.track}"
        s.artist = t["artist"] or cue["artist"] or whole.artist
        s.artists = split_artists([s.artist]) if s.artist else []
        s.albumartist = cue["artist"] or whole.albumartist
        s.album = cue["album"] or whole.album
        s.year = cue["year"] or whole.year
        if cue["genre"]:
            s.genres = [cue["genre"]]
        s.gain, s.peak, s.lyrics, s.cue = None, 0.0, "", ""
        s.album_gain = whole.album_gain if whole.album_gain is not None else whole.gain
        s.album_peak = whole.album_peak or whole.peak
        out.append(s)
    return out
