"""Writing tags, safely, with undo. No Qt in here.

A file is never changed where it is. It's copied beside itself, the copy gets the new tags and is written to the disk, then read
back and checked: the tags are what was asked for, the sound is as long as before, and the old file can be made again from the new
one to the byte. What that takes is kept first, then the copy takes the file's place in one step (a single rename, with the file's
attributes and the time it was made carried over first). A power cut at any moment leaves the old file or the new one, never half of either; the next
start tidies up what was left over. Undo works the same way, also after a restart.

Fields are the editor's names; values are text, "" to remove one. The cover is the picture's bytes, b"" to remove it.
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import mmap
import os
import re
import sqlite3
import struct
import time
import zlib
from ctypes import wintypes
from dataclasses import dataclass, field

import mutagen
from mutagen import apev2, asf, id3, mp4
from mutagen.flac import FLAC, Picture

FIELDS = ("title", "artist", "album", "albumartist", "track", "tracks", "disc", "discs", "year", "genre", "composer", "lyricist", "conductor",
          "performers", "work", "movement", "movement_no", "movements", "comment", "lyrics", "bpm", "key", "compilation",
          "mb_track", "mb_album", "mb_artist", "mb_albumartist", "mb_releasegroup", "cover")
LABELS = {"title": "Title", "artist": "Artist", "album": "Album", "albumartist": "Album artist", "track": "Track", "tracks": "Tracks",
          "disc": "Disc", "discs": "Discs", "year": "Year", "genre": "Genre", "composer": "Composer", "lyricist": "Lyricist",
          "conductor": "Conductor", "performers": "Performers", "work": "Work", "movement": "Movement", "movement_no": "Movement number",
          "movements": "Movements", "comment": "Comment", "lyrics": "Lyrics", "bpm": "BPM", "key": "Key", "compilation": "Compilation",
          "mb_track": "MusicBrainz recording", "mb_album": "MusicBrainz release", "mb_artist": "MusicBrainz artist",
          "mb_albumartist": "MusicBrainz album artist", "mb_releasegroup": "MusicBrainz release group", "cover": "Cover"}
TMP = ".lyrelight-tmp"      # the copy that's being written, beside the file


class TagError(Exception):
    """Why a file wasn't written, in words for the listener"""


# ---------------------------------------------------------------------- the kinds of tags
def _pair(text: str) -> tuple[str, str]:
    a, _, b = str(text or "").partition("/")
    return a.strip(), b.strip()


def _joined(n: str, total: str) -> str:
    return f"{n}/{total}" if n and total else n or (f"0/{total}" if total else "")


def _people(text: str) -> list[tuple[str, str]]:
    """Performers, one a line: "Name (instrument)" → (instrument, name)"""
    out = []
    for line in str(text or "").splitlines():
        line = line.strip()
        if line:
            m = re.match(r"^(.*?)\s*\(([^()]*)\)\s*$", line)
            out.append((m.group(2).strip(), m.group(1).strip()) if m else ("", line))
    return out


def _people_text(people) -> str:
    return "\n".join(f"{name} ({role})" if role else name for role, name in people)


def _mime(data: bytes) -> str:
    return "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/webp" if data[8:12] == b"WEBP" else "image/gif" if data[:4] == b"GIF8" else "image/jpeg"


class _ID3:
    TEXT = {"title": "TIT2", "artist": "TPE1", "albumartist": "TPE2", "album": "TALB", "genre": "TCON", "composer": "TCOM", "lyricist": "TEXT",
            "conductor": "TPE3", "movement": "MVNM", "bpm": "TBPM", "key": "TKEY", "compilation": "TCMP", "year": "TDRC"}
    PAIR = {"track": ("TRCK", 0), "tracks": ("TRCK", 1), "disc": ("TPOS", 0), "discs": ("TPOS", 1), "movement_no": ("MVIN", 0), "movements": ("MVIN", 1)}
    TXXX = {"work": "WORK", "mb_album": "MusicBrainz Album Id", "mb_artist": "MusicBrainz Artist Id", "mb_albumartist": "MusicBrainz Album Artist Id",
            "mb_releasegroup": "MusicBrainz Release Group Id"}
    MB = "http://musicbrainz.org"
    fields = set(FIELDS)

    def __init__(self, t, old23: bool):
        self.t, self.old23 = t, old23

    def _text(self, fid) -> str:
        f = self.t.getall(fid)
        return "\0".join(str(x) for x in f[0].text) if f and getattr(f[0], "text", None) else ""

    def _txxx(self, desc):
        return [f for f in self.t.getall("TXXX") if str(f.desc).lower() == desc.lower()]

    def get(self, k):
        t = self.t
        if k in self.TEXT:
            return self._text(self.TEXT[k]).replace("\0", "; ")
        if k in self.PAIR:
            fid, i = self.PAIR[k]
            return _pair(self._text(fid))[i]
        if k == "work":
            f = self._txxx("WORK")
            return "; ".join(str(x) for x in f[0].text) if f else self._text("GRP1")
        if k in self.TXXX:
            f = self._txxx(self.TXXX[k])
            return "; ".join(str(x) for x in f[0].text) if f else ""
        if k == "mb_track":
            f = [u for u in t.getall("UFID") if u.owner == self.MB]
            return f[0].data.decode("ascii", "replace") if f else ""
        if k in ("comment", "lyrics"):
            f = [x for x in t.getall("COMM" if k == "comment" else "USLT") if not x.desc]
            return str(f[0].text if k == "lyrics" else "\n".join(f[0].text)) if f else ""
        if k == "performers":
            f = t.getall("TMCL") or (t.getall("TIPL") if self.old23 else [])
            return _people_text([tuple(p) for p in f[0].people]) if f else ""
        if k == "cover":
            ps = t.getall("APIC")
            front = [p for p in ps if p.type == 3] or ps
            return bytes(front[0].data) if front else b""
        return ""

    def set(self, k, v):
        t = self.t
        if k in self.TEXT:
            fid = self.TEXT[k]
            t.delall(fid)
            if v:
                many = k in ("artist", "genre", "composer") and not self.old23   # 2.3 has no lists: kept as "a; b", which Lyrelight reads
                t.add(getattr(id3, fid)(encoding=3, text=[x for x in re.split(r"\s*;\s*", v) if x] if many else [v]))
        elif k in self.PAIR:
            fid, i = self.PAIR[k]
            p = list(_pair(self._text(fid)))
            p[i] = v
            t.delall(fid)
            if _joined(*p):
                t.add(getattr(id3, fid)(encoding=3, text=[_joined(*p)]))
        elif k in self.TXXX:
            for f in self._txxx(self.TXXX[k]):
                t.delall(f.HashKey)
            if v:
                t.add(id3.TXXX(encoding=3, desc=self.TXXX[k], text=[v]))
            if k == "work" and t.getall("GRP1"):  # where some players keep it
                t.delall("GRP1")
                if v:
                    t.add(id3.GRP1(encoding=3, text=[v]))
        elif k == "mb_track":
            t.delall("UFID:" + self.MB)
            if v:
                t.add(id3.UFID(owner=self.MB, data=v.encode("ascii", "replace")))
        elif k in ("comment", "lyrics"):
            fid = "COMM" if k == "comment" else "USLT"
            for f in [x for x in t.getall(fid) if not x.desc]:
                t.delall(f.HashKey)
            if v:
                t.add((id3.COMM if k == "comment" else id3.USLT)(encoding=3, lang="eng", desc="", text=v if k == "lyrics" else [v]))
        elif k == "performers":
            t.delall("TMCL")
            if self.old23:
                t.delall("TIPL")
            if v:
                t.add(id3.TMCL(encoding=3, people=[list(p) for p in _people(v)]))
        elif k == "cover":
            t.delall("APIC")
            if v:
                t.add(id3.APIC(encoding=3, mime=_mime(v), type=3, desc="", data=v))


class _MP4:
    TEXT = {"title": "\xa9nam", "artist": "\xa9ART", "albumartist": "aART", "album": "\xa9alb", "genre": "\xa9gen", "composer": "\xa9wrt",
            "year": "\xa9day", "comment": "\xa9cmt", "lyrics": "\xa9lyr", "work": "\xa9wrk", "movement": "\xa9mvn"}
    PAIR = {"track": ("trkn", 0), "tracks": ("trkn", 1), "disc": ("disk", 0), "discs": ("disk", 1)}
    INT = {"bpm": "tmpo", "movement_no": "\xa9mvi", "movements": "\xa9mvc"}
    FREE = {"lyricist": "LYRICIST", "conductor": "CONDUCTOR", "key": "initialkey", "performers": "PERFORMER", "mb_album": "MusicBrainz Album Id",
            "mb_artist": "MusicBrainz Artist Id", "mb_albumartist": "MusicBrainz Album Artist Id", "mb_releasegroup": "MusicBrainz Release Group Id",
            "mb_track": "MusicBrainz Track Id"}
    fields = set(FIELDS)

    def __init__(self, t):
        self.t = t

    def _free(self, name):
        return [k for k in self.t if k.lower() == ("----:com.apple.itunes:" + name).lower()]

    def get(self, k):
        t = self.t
        if k in self.TEXT:
            return "; ".join(str(x) for x in t.get(self.TEXT[k], []))
        if k in self.PAIR:
            key, i = self.PAIR[k]
            v = t.get(key)
            n = v[0][i] if v and len(v[0]) > i else 0
            return str(n) if n else ""
        if k in self.INT:
            v = t.get(self.INT[k])
            return str(v[0]) if v else ""
        if k == "compilation":
            return "1" if t.get("cpil") else ""
        if k in self.FREE:
            keys = self._free(self.FREE[k])
            vals = [bytes(x).decode("utf-8", "replace") for x in t[keys[0]]] if keys else []
            return ("\n" if k == "performers" else "; ").join(vals)
        if k == "cover":
            c = t.get("covr")
            return bytes(c[0]) if c else b""
        return ""

    def set(self, k, v):
        t = self.t
        if k in self.TEXT:
            t.pop(self.TEXT[k], None)
            if v:
                t[self.TEXT[k]] = [v]
        elif k in self.PAIR:
            key, i = self.PAIR[k]
            old = t.get(key)
            p = list(old[0]) if old else [0, 0]
            p += [0] * (2 - len(p))
            p[i] = int(v) if str(v).isdigit() else 0
            t.pop(key, None)
            if p[0] or p[1]:
                t[key] = [tuple(p[:2])]
        elif k in self.INT:
            t.pop(self.INT[k], None)
            if str(v).strip():
                n = int(float(v)) if re.fullmatch(r"\s*\d+(\.\d+)?\s*", str(v)) else None
                if n is None:
                    raise TagError(f"{LABELS[k]} must be a number here")
                t[self.INT[k]] = [n]
        elif k == "compilation":
            t.pop("cpil", None)
            if v and v not in ("0", "no"):
                t["cpil"] = True
        elif k in self.FREE:
            for key in self._free(self.FREE[k]):
                del t[key]
            if v:
                vals = [x for x in (v.splitlines() if k == "performers" else [v]) if x.strip()]
                t["----:com.apple.iTunes:" + self.FREE[k]] = [mp4.MP4FreeForm(x.encode("utf-8")) for x in vals]
        elif k == "cover":
            t.pop("covr", None)
            if v:
                t["covr"] = [mp4.MP4Cover(v, mp4.MP4Cover.FORMAT_PNG if _mime(v) == "image/png" else mp4.MP4Cover.FORMAT_JPEG)]


class _Vorbis:
    KEYS = {"title": "TITLE", "artist": "ARTIST", "albumartist": "ALBUMARTIST", "album": "ALBUM", "genre": "GENRE", "composer": "COMPOSER",
            "lyricist": "LYRICIST", "conductor": "CONDUCTOR", "work": "WORK", "movement": "MOVEMENTNAME", "movement_no": "MOVEMENT",
            "movements": "MOVEMENTTOTAL", "year": "DATE", "comment": "COMMENT", "lyrics": "LYRICS", "bpm": "BPM", "key": "INITIALKEY",
            "compilation": "COMPILATION", "performers": "PERFORMER", "mb_album": "MUSICBRAINZ_ALBUMID", "mb_artist": "MUSICBRAINZ_ARTISTID",
            "mb_albumartist": "MUSICBRAINZ_ALBUMARTISTID", "mb_releasegroup": "MUSICBRAINZ_RELEASEGROUPID", "mb_track": "MUSICBRAINZ_TRACKID"}
    ALSO = {"albumartist": ("ALBUM ARTIST",), "year": ("YEAR",), "lyrics": ("UNSYNCEDLYRICS",), "key": ("KEY",)}   # other names it has
    PAIR = {"track": ("TRACKNUMBER", "TRACKTOTAL", "TOTALTRACKS"), "disc": ("DISCNUMBER", "DISCTOTAL", "TOTALDISCS")}
    fields = set(FIELDS)

    def __init__(self, t, f):
        self.t, self.f = t, f

    def _get(self, key) -> list[str]:
        return [str(x) for x in self.t.get(key, [])] if key in self.t else []

    def get(self, k):
        if k in ("track", "disc", "tracks", "discs"):
            num, total, total2 = self.PAIR[k.rstrip("s")]
            n, t2 = _pair((self._get(num) or [""])[0])
            if k in ("track", "disc"):
                return n
            return (self._get(total) or self._get(total2) or [t2])[0]
        if k == "cover":
            if isinstance(self.f, FLAC):
                ps = self.f.pictures
                front = [p for p in ps if p.type == 3] or ps
                return bytes(front[0].data) if front else b""
            for b64 in self._get("METADATA_BLOCK_PICTURE"):
                try:
                    return bytes(Picture(base64.b64decode(b64)).data)
                except Exception:
                    continue
            return b""
        if k in self.KEYS:
            vals = self._get(self.KEYS[k])
            for other in self.ALSO.get(k, ()):
                vals = vals or self._get(other)
            return ("\n" if k == "performers" else "; ").join(vals)
        return ""

    def set(self, k, v):
        t = self.t
        if k in ("track", "disc", "tracks", "discs"):
            num, total, total2 = self.PAIR[k.rstrip("s")]
            n, t2 = _pair((self._get(num) or [""])[0])
            tot = (self._get(total) or self._get(total2) or [t2])[0]
            if k in ("track", "disc"):
                n = v
            else:
                tot = v
            for key in (num, total, total2):
                if key in t:
                    del t[key]
            if n:
                t[num] = [n]
            if tot:
                t[total] = [tot]
        elif k == "cover":
            if isinstance(self.f, FLAC):
                self.f.clear_pictures()
                if v:
                    p = Picture()
                    p.type, p.mime, p.desc, p.data = 3, _mime(v), "", v
                    self.f.add_picture(p)
            else:
                for key in ("METADATA_BLOCK_PICTURE", "COVERART", "COVERARTMIME"):
                    if key in t:
                        del t[key]
                if v:
                    p = Picture()
                    p.type, p.mime, p.desc, p.data = 3, _mime(v), "", v
                    t["METADATA_BLOCK_PICTURE"] = [base64.b64encode(p.write()).decode("ascii")]
        elif k in self.KEYS:
            for key in (self.KEYS[k],) + self.ALSO.get(k, ()):
                if key in t:
                    del t[key]
            if v:
                t[self.KEYS[k]] = [x for x in v.splitlines() if x.strip()] if k == "performers" else [v]


class _ASF:
    KEYS = {"title": "Title", "artist": "Author", "albumartist": "WM/AlbumArtist", "album": "WM/AlbumTitle", "genre": "WM/Genre",
            "composer": "WM/Composer", "lyricist": "WM/Writer", "conductor": "WM/Conductor", "year": "WM/Year", "comment": "Description",
            "lyrics": "WM/Lyrics", "bpm": "WM/BeatsPerMinute", "key": "WM/InitialKey", "work": "WM/ContentGroupDescription",
            "track": "WM/TrackNumber", "tracks": "TotalTracks", "disc": "WM/PartOfSet", "discs": "TotalDiscs", "compilation": "WM/IsCompilation",
            "mb_album": "MusicBrainz/Album Id", "mb_artist": "MusicBrainz/Artist Id", "mb_albumartist": "MusicBrainz/Album Artist Id",
            "mb_releasegroup": "MusicBrainz/Release Group Id", "mb_track": "MusicBrainz/Track Id"}
    fields = set(KEYS) | {"cover"}

    def __init__(self, t):
        self.t = t

    def get(self, k):
        if k == "cover":
            for p in self.t.get("WM/Picture", []):
                try:
                    return _asf_picture(bytes(p.value))
                except (struct.error, ValueError):
                    continue
            return b""
        vals = self.t.get(self.KEYS.get(k, ""), [])
        return "; ".join(str(x.value) if not isinstance(x.value, bytes) else x.value.decode("utf-16-le", "replace") for x in vals)

    def set(self, k, v):
        t = self.t
        key = "WM/Picture" if k == "cover" else self.KEYS[k]
        if key in t:
            del t[key]
        if not v:
            return
        if k == "cover":
            m = _mime(v).encode("utf-16-le") + b"\0\0"
            t[key] = [asf.ASFByteArrayAttribute(struct.pack("<bI", 3, len(v)) + m + b"\0\0" + v)]
        elif k in ("track", "tracks", "discs") and str(v).isdigit():
            t[key] = [asf.ASFDWordAttribute(int(v))]
        else:
            t[key] = [asf.ASFUnicodeAttribute(str(v))]


def _asf_picture(b: bytes) -> bytes:
    size = struct.unpack_from("<I", b, 1)[0]
    at = 5
    for _ in range(2):  # the type of picture, then a description, each ending in two zero bytes
        while b[at:at + 2] != b"\0\0":
            at += 2
        at += 2
    return b[at:at + size]


class _APE:
    KEYS = {"title": "Title", "artist": "Artist", "albumartist": "Album Artist", "album": "Album", "genre": "Genre", "composer": "Composer",
            "lyricist": "Lyricist", "conductor": "Conductor", "work": "Work", "movement": "MovementName", "movement_no": "Movement",
            "movements": "MovementTotal", "year": "Year", "comment": "Comment", "lyrics": "Lyrics", "bpm": "BPM", "key": "Key",
            "compilation": "Compilation", "performers": "Performer", "mb_album": "MUSICBRAINZ_ALBUMID", "mb_artist": "MUSICBRAINZ_ARTISTID",
            "mb_albumartist": "MUSICBRAINZ_ALBUMARTISTID", "mb_releasegroup": "MUSICBRAINZ_RELEASEGROUPID", "mb_track": "MUSICBRAINZ_TRACKID"}
    PAIR = {"track": ("Track", 0), "tracks": ("Track", 1), "disc": ("Disc", 0), "discs": ("Disc", 1)}
    COVER = "Cover Art (Front)"
    fields = set(FIELDS)

    def __init__(self, t):
        self.t = t

    def _get(self, key) -> list[str]:
        v = self.t.get(key)
        return list(v) if v is not None and v.kind == apev2.TEXT else []

    def get(self, k):
        if k in self.PAIR:
            key, i = self.PAIR[k]
            return _pair((self._get(key) or [""])[0])[i]
        if k == "cover":
            v = self.t.get(self.COVER)
            if v is None or v.kind != apev2.BINARY:
                return b""
            raw = bytes(v)
            return raw[raw.index(b"\0") + 1:] if b"\0" in raw[:256] else raw
        return ("\n" if k == "performers" else "; ").join(self._get(self.KEYS.get(k, "")))

    def set(self, k, v):
        t = self.t
        if k in self.PAIR:
            key, i = self.PAIR[k]
            p = list(_pair((self._get(key) or [""])[0]))
            p[i] = v
            if key in t:
                del t[key]
            if _joined(*p):
                t[key] = _joined(*p)
        elif k == "cover":
            if self.COVER in t:
                del t[self.COVER]
            if v:
                t[self.COVER] = apev2.APEValue(("cover.png" if _mime(v) == "image/png" else "cover.jpg").encode() + b"\0" + v, apev2.BINARY)
        else:
            key = self.KEYS[k]
            if key in t:
                del t[key]
            if v:
                t[key] = [x for x in v.splitlines() if x.strip()] if k == "performers" else v


def _open(path: str, kind=None):
    """The file as mutagen has it, of the same kind as kind if that's given (a copy has another ending)"""
    try:
        f = kind(path) if kind is not None else mutagen.File(path)
    except Exception as e:  # whatever a damaged tag can do
        raise TagError(f"its tags can't be read ({str(e)[:120]})") from e
    if f is None:
        raise TagError("Lyrelight can't write tags into this kind of file")
    return f


def _tags(f, make: bool = False):
    """The kind of tags the file has, with what can be read and written in them"""
    if f.tags is None:
        if not make or not hasattr(f, "add_tags"):
            if make:
                raise TagError("Lyrelight can't write tags into this kind of file")
            return None
        try:
            f.add_tags()
        except Exception as e:
            raise TagError("Lyrelight can't write tags into this kind of file") from e
    t = f.tags
    if isinstance(t, id3.ID3):
        return _ID3(t, getattr(t, "version", (2, 4, 0))[1] < 4)
    if isinstance(t, mp4.MP4Tags):
        return _MP4(t)
    if isinstance(t, asf.ASFTags):
        return _ASF(t)
    if isinstance(t, apev2.APEv2):
        return _APE(t)
    if hasattr(t, "vendor"):     # Vorbis comments: FLAC, Ogg Vorbis, Opus, Speex, Ogg FLAC
        return _Vorbis(t, f)
    raise TagError("Lyrelight can't write this kind of tags")


def _values(f, cover: bool = True) -> dict:
    tg = _tags(f)
    if tg is None:
        out = {k: "" for k in (FIELDS if hasattr(f, "add_tags") else ())}
    else:
        out = {k: tg.get(k) for k in FIELDS if k in tg.fields}
    if "cover" in out:
        c = out["cover"] or b""
        out["cover"] = c if cover else cover_token(c)
    return out


def cover_token(data: bytes) -> str:
    """A cover told apart from others without keeping it: '' for none"""
    return hashlib.sha1(data).hexdigest()[:16] + f":{len(data)}" if data else ""


def read(path: str, kind=None, cover: bool = True) -> dict:
    """Every field the editor shows, as the file has it now; those the file can't have are left out. cover=False: the cover as a
    token (cover_token), not its bytes."""
    return _values(_open(path, kind), cover)


def writable(path: str) -> str:
    """'' if tags can be written into this file, else why not"""
    try:
        f = _open(path)
        if f.tags is None and not hasattr(f, "add_tags"):
            return "Lyrelight can't write tags into this kind of file"
    except TagError as e:
        return str(e)
    if not os.access(path, os.W_OK):
        return "the file can only be read"
    return ""


def _info(f) -> tuple:
    i = f.info
    return (round(float(getattr(i, "length", 0) or 0), 2), int(getattr(i, "sample_rate", 0) or 0), int(getattr(i, "channels", 0) or 0))


def _apply(tmp: str, kind, info: tuple, fields: dict):
    """The new tags into tmp, read back and checked"""
    f = _open(tmp, kind)
    tg = _tags(f, make=True)
    bad = [LABELS.get(k, k) for k in fields if k not in tg.fields]
    if bad:
        raise TagError(f"this kind of file has no place for: {', '.join(bad)}")
    for k, v in fields.items():
        tg.set(k, bytes(v or b"") if k == "cover" else str(v or "").strip())
    try:
        if isinstance(tg, _ID3) and tg.old23:   # kept as the version it was
            f.tags.update_to_v23()
            f.save(v2_version=3)
        else:
            f.save()
    except Exception as e:
        raise TagError(f"the tags couldn't be written ({str(e)[:120]})") from e
    g = _open(tmp, kind)
    if _info(g) != info:
        raise TagError("the copy didn't come out right (its sound changed), so the file was left as it was")
    got = _values(g)
    wrong = [LABELS.get(k, k) for k, v in fields.items() if not _same(k, got.get(k), v)]
    if wrong:
        raise TagError(f"read back, these weren't as written: {', '.join(wrong)}")


def _same(k, got, want) -> bool:
    if k == "cover":
        return bytes(got or b"") == bytes(want or b"")
    g, w = (" ".join(str(s or "").replace("\r", "").split()).lower() for s in (got, want))
    if k in ("track", "tracks", "disc", "discs", "movement_no", "movements", "bpm"):
        try:
            return float(g or 0) == float(w or 0)
        except ValueError:
            return g == w
    if k == "compilation":
        return (g not in ("", "0", "no", "false")) == (w not in ("", "0", "no", "false"))
    if k in ("artist", "genre", "composer"):
        return [x.strip() for x in g.split(";") if x.strip()] == [x.strip() for x in w.split(";") if x.strip()]
    return g == w


# ---------------------------------------------------------------------- the way back, to the byte
def _sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _sha_or_none(path: str):
    try:
        return _sha(path) if path and os.path.isfile(path) else None
    except OSError:
        return None


class _Mapped:
    """A file's bytes, read without loading them all"""

    def __init__(self, path: str):
        self.f = open(path, "rb")
        try:
            self.m = mmap.mmap(self.f.fileno(), 0, access=mmap.ACCESS_READ) if os.fstat(self.f.fileno()).st_size else b""
        except (OSError, ValueError):
            self.f.close()
            raise

    def __enter__(self):
        return self.m

    def __exit__(self, *_):
        if isinstance(self.m, mmap.mmap):
            self.m.close()
        self.f.close()


CELL = 16


def _shift(old, new) -> int:
    """How far the part that's the same (the sound) has moved: tags at the start grew or shrank, or none did"""
    lo, ln = len(old), len(new)
    best, score = 0, -1
    for s in dict.fromkeys((ln - lo, 0)):
        a, b = max(0, -s), min(lo, ln - s)
        if b - a < 64:
            continue
        hits = sum(old[p:p + 64] == new[p + s:p + s + 64] for p in (a + (b - a - 64) * k // 47 for k in range(48)))
        if hits > score:
            best, score = s, hits
    return best


def delta(old, new) -> bytes:
    """What it takes to make old again from new: the bytes of old that aren't in new where the sound has moved to"""
    lo, ln = len(old), len(new)
    s = _shift(old, new)
    a, b = max(0, -s), min(lo, ln - s)
    if b - a < 64:
        a = b = lo
    pieces: list[list] = []

    def walk(x, y, step):
        for i in range(x, y, step):
            j = min(y, i + step)
            if old[i:j] == new[i + s:j + s]:
                continue
            if step <= CELL:
                if pieces and pieces[-1][0] + len(pieces[-1][1]) == i:
                    pieces[-1][1] += old[i:j]
                else:
                    pieces.append([i, bytearray(old[i:j])])
            else:
                walk(i, j, max(CELL, step // 16))
    walk(a, b, 1 << 20)
    head, tail = bytes(old[:a]), bytes(old[b:])
    meta = json.dumps({"s": s, "a": a, "b": b, "size": lo, "new": ln, "h": len(head), "t": len(tail), "p": [[p[0], len(p[1])] for p in pieces]}).encode()
    return zlib.compress(struct.pack("<I", len(meta)) + meta + head + tail + b"".join(bytes(p[1]) for p in pieces), 6)


def rebuild(new, blob: bytes):
    """old again, in pieces, from new and delta()'s answer"""
    raw = zlib.decompress(blob)
    n = struct.unpack_from("<I", raw)[0]
    meta = json.loads(raw[4:4 + n])
    if len(new) != meta["new"]:
        raise TagError("the file isn't the one that was written")
    at = 4 + n
    head, tail = raw[at:at + meta["h"]], raw[at + meta["h"]:at + meta["h"] + meta["t"]]
    at += meta["h"] + meta["t"]
    patches = []
    for off, size in meta["p"]:
        patches.append((off, raw[at:at + size]))
        at += size
    s, a, b = meta["s"], meta["a"], meta["b"]
    yield head
    i, pi = a, 0
    while i < b:
        j = min(b, i + (1 << 20))
        chunk = bytearray(new[i + s:j + s])
        while pi < len(patches) and patches[pi][0] < j:
            off, p = patches[pi]
            x, y = max(off, i), min(off + len(p), j)
            chunk[x - i:y - i] = p[x - off:y - off]
            if off + len(p) > j:
                break
            pi += 1
        yield bytes(chunk)
        i = j
    yield tail


def _rebuilt_sha(new, blob) -> str:
    h = hashlib.sha256()
    for piece in rebuild(new, blob):
        h.update(piece)
    return h.hexdigest()


# ---------------------------------------------------------------------- putting a file in place
if os.name == "nt":
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.MoveFileExW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    _k32.MoveFileExW.restype = wintypes.BOOL
    _k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _k32.CreateFileW.restype = wintypes.HANDLE
    _FT = ctypes.POINTER(wintypes.FILETIME)
    _k32.GetFileTime.argtypes = [wintypes.HANDLE, _FT, _FT, _FT]
    _k32.SetFileTime.argtypes = [wintypes.HANDLE, _FT, _FT, _FT]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
    _k32.GetFileAttributesW.restype = wintypes.DWORD
    _k32.SetFileAttributesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    _BAD = wintypes.HANDLE(-1).value


def _long(p: str) -> str:
    p = os.path.abspath(p)
    if len(p) < 240 or p.startswith("\\\\?\\"):
        return p
    return "\\\\?\\UNC\\" + p[2:] if p.startswith("\\\\") else "\\\\?\\" + p


def _handle(path: str, access: int):
    h = _k32.CreateFileW(_long(path), access, 7, None, 3, 0x02000000, None)   # share all, open existing
    return None if h in (None, _BAD) else h


def _same_look(path: str, tmp: str):
    """The copy gets the file's attributes and the time it was made, so once in place it's the same file to Explorer"""
    made = wintypes.FILETIME()
    h = _handle(path, 0x80)              # read attributes
    if h is not None:
        ok = _k32.GetFileTime(h, ctypes.byref(made), None, None)
        _k32.CloseHandle(h)
        g = _handle(tmp, 0x100) if ok else None   # write attributes
        if g is not None:
            _k32.SetFileTime(g, ctypes.byref(made), None, None)
            _k32.CloseHandle(g)
    a = _k32.GetFileAttributesW(_long(path))
    if a != 0xFFFFFFFF and a & 0x2006:   # hidden, system, not indexed
        _k32.SetFileAttributesW(_long(tmp), (a & 0x2026) or 0x80)


def _swap(tmp: str, path: str):
    """The written copy takes the file's place in one step: one rename, which the file system does whole or not at all. (ReplaceFile
    isn't one step: stopped inside it, it leaves its own copy of the old file beside the new one.)"""
    if os.name != "nt":
        os.replace(tmp, path)
        return
    _same_look(path, tmp)
    e = 0
    for wait in WAITS:      # a player letting go of it, a virus scanner or the indexer having a look: a moment
        if _k32.MoveFileExW(_long(tmp), _long(path), 0x1 | 0x8):   # replace, write through
            return
        e = ctypes.get_last_error()
        if e not in (5, 32, 33) or (e == 5 and _readonly(path)):
            break
        time.sleep(wait)
    if e:
        if e in (32, 33, 1175):
            raise TagError("the file is in use (playing?): try again when it isn't")
        if e == 5:
            if _readonly(path):
                raise TagError("the file is read-only")
            raise TagError("the file is in use (playing?), or Windows doesn't let it be changed")
        raise TagError(f"Windows couldn't put it in place ({ctypes.FormatError(e).strip()})")


WAITS = (.05, .1, .15, .2, .3, .4, .5, .6)     # about 2.3 s in all


def _readonly(path: str) -> bool:
    a = _k32.GetFileAttributesW(_long(path))
    return a != 0xFFFFFFFF and bool(a & 0x1)


def _sync(path: str):
    with open(path, "rb+") as f:
        os.fsync(f.fileno())


def _drop(path: str):
    try:
        os.remove(path)
    except OSError:
        pass


def _copy(src: str, dst: str):
    with open(src, "rb") as a, open(dst, "wb") as b:
        while True:
            chunk = a.read(1 << 20)
            if not chunk:
                break
            b.write(chunk)


def _why(e: OSError) -> str:
    if getattr(e, "winerror", None) in (32, 33):
        return "the file is in use (playing?): try again when it isn't"
    if getattr(e, "winerror", None) == 5 or isinstance(e, PermissionError):
        return "Windows doesn't let it be changed (read-only, or no permission)"
    if getattr(e, "winerror", None) == 112 or getattr(e, "errno", None) == 28:
        return "the disk is full"
    if isinstance(e, FileNotFoundError):
        return "it isn't there any more"
    return (e.strerror or str(e))[:160]


# ---------------------------------------------------------------------- what was done, kept for undo
@dataclass
class Plan:
    path: str
    fields: dict = field(default_factory=dict)      # field: new value
    rename: str = ""                                 # a new name in the same folder, or "" to keep it


@dataclass
class Result:
    batch: int = 0
    done: list = field(default_factory=list)        # (path as it was, path as it is)
    failed: list = field(default_factory=list)      # (path, why)
    stopped: bool = False


class History:
    """The tag changes made, newest first, each with what it takes to undo it to the byte. One SQLite file; what a change will do is on
    the disk before the file is touched, so a power cut at any moment leaves the file old or new and the history knows which."""

    def __init__(self, file: str):
        self.file = file
        self.db = sqlite3.connect(file, timeout=20, isolation_level=None, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS batches(id INTEGER PRIMARY KEY, at REAL, what TEXT, state TEXT, undoes INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY, batch INTEGER, pos INTEGER, path TEXT, new_path TEXT DEFAULT '',
                tmp TEXT DEFAULT '', old_sha TEXT DEFAULT '', old_size INTEGER DEFAULT 0, new_sha TEXT DEFAULT '', new_size INTEGER DEFAULT 0,
                old_time REAL DEFAULT 0, back BLOB, state TEXT, note TEXT DEFAULT '');
            CREATE INDEX IF NOT EXISTS items_batch ON items(batch, pos);""")

    def close(self):
        self.db.close()

    def batches(self, limit: int = 200) -> list[dict]:
        out = []
        for bid, at, what, state, undoes in self.db.execute("SELECT id, at, what, state, undoes FROM batches ORDER BY id DESC LIMIT ?", (limit,)).fetchall():
            n = dict(self.db.execute("SELECT state, count(*) FROM items WHERE batch=? GROUP BY state", (bid,)).fetchall())
            files = self.db.execute("SELECT count(DISTINCT pos) FROM items WHERE batch=?", (bid,)).fetchone()[0]
            out.append({"id": bid, "at": at, "what": what, "state": state, "undoes": undoes, "files": files, "done": n.get("done", 0),
                        "undone": n.get("undone", 0), "lost": n.get("lost", 0)})
        return out

    def items(self, batch: int) -> list[tuple]:
        return self.db.execute("SELECT path, new_path, state, note FROM items WHERE batch=? ORDER BY pos, id", (batch,)).fetchall()

    def size(self) -> int:
        return sum(os.path.getsize(self.file + x) for x in ("", "-wal") if os.path.exists(self.file + x))

    def forget(self, keep_days: float = 0, before: int = 0):
        """Lets go of the way back for old changes: those older than keep_days, or before batch id 'before'"""
        cut = time.time() - keep_days * 86400 if keep_days else None
        ids = [r[0] for r in self.db.execute("SELECT id FROM batches WHERE state NOT IN ('writing') AND (id < ? OR at < ?)",
                                             (before or 0, cut if cut is not None else -1)).fetchall()]
        for bid in ids:
            self.db.execute("DELETE FROM items WHERE batch=?", (bid,))
            self.db.execute("DELETE FROM batches WHERE id=?", (bid,))
        if ids:
            self.db.execute("VACUUM")
        return len(ids)

    def recover(self) -> int:
        """After a power cut or a crash: each file that was being written is the old one or the new one, and is said to be. Copies left
        half written go. Says how many files were looked at."""
        rows = self.db.execute("SELECT id, path, new_path, tmp, old_sha, new_sha, state FROM items WHERE state IN ('copying', 'writing')").fetchall()
        for iid, path, new_path, tmp, old_sha, new_sha, state in rows:
            if state == "copying":          # stopped before anything was decided: the file wasn't touched
                if tmp:
                    _drop(tmp)
                self.db.execute("DELETE FROM items WHERE id=?", (iid,))
                continue
            if new_path:                    # a new name
                now, was = _sha_or_none(new_path), _sha_or_none(path)
                state = "done" if now == new_sha and was is None else "unwritten" if was == old_sha and now is None else "lost"
            else:
                now = _sha_or_none(path)
                state = "done" if now == new_sha else "unwritten" if now == old_sha else "lost"
                if now is None and tmp and _sha_or_none(tmp) == new_sha:   # taken away but not yet put back: put it in place
                    os.replace(tmp, path)
                    state = "done"
                if tmp and (state != "lost" or now is not None):
                    _drop(tmp)
            if state == "unwritten":
                self.db.execute("DELETE FROM items WHERE id=?", (iid,))
            else:
                self.db.execute("UPDATE items SET state=?, tmp='', note=? WHERE id=?",
                                (state, "" if state == "done" else "not as it was left: changed elsewhere, or missing", iid))
        for (bid,) in self.db.execute("SELECT id FROM batches WHERE state='writing'").fetchall():
            self._close_batch(bid)
        undoing = self.db.execute("SELECT id, batch, path, new_path, old_sha FROM items WHERE state='undoing'").fetchall()
        for iid, bid, path, new_path, old_sha in undoing:     # stopped while being undone: which it is now
            back = (os.path.exists(path) and not os.path.exists(new_path)) if new_path else _sha_or_none(path) == old_sha
            self.db.execute("UPDATE items SET state=? WHERE id=?", ("undone" if back else "done", iid))
            left = self.db.execute("SELECT count(*) FROM items WHERE batch=? AND state='done'", (bid,)).fetchone()[0]
            self.db.execute("UPDATE batches SET state=? WHERE id=?", ("undone" if not left else "partly undone", bid))
        return len(rows) + len(undoing)

    def _close_batch(self, bid: int):
        if self.db.execute("SELECT count(*) FROM items WHERE batch=? AND state IN ('done', 'undone', 'lost')", (bid,)).fetchone()[0]:
            self.db.execute("UPDATE batches SET state='done' WHERE id=? AND state='writing'", (bid,))
        else:
            self.db.execute("DELETE FROM items WHERE batch=?", (bid,))
            self.db.execute("DELETE FROM batches WHERE id=?", (bid,))

    # ---- writing
    def write(self, what: str, plans: list[Plan], progress=None, stop=None) -> Result:
        """The changes, one file after another. progress(i, n, path); stop() says whether to stop before the next file."""
        r = Result()
        r.batch = self.db.execute("INSERT INTO batches(at, what, state) VALUES(?,?, 'writing')", (time.time(), what)).lastrowid
        for i, plan in enumerate(plans):
            if stop is not None and stop():
                r.stopped = True
                break
            if progress is not None:
                progress(i, len(plans), plan.path)
            try:
                now, changed = plan.path, False
                if plan.fields:
                    f = _open(plan.path)
                    kind, info = type(f), _info(f)
                    del f
                    changed = self._content(r.batch, i, plan.path, lambda tmp, p=plan: (_copy(p.path, tmp), _apply(tmp, kind, info, p.fields)))
                new_name = os.path.basename(plan.rename) if plan.rename else ""
                if new_name and new_name != os.path.basename(plan.path):
                    now = self._rename(r.batch, i, plan.path, os.path.join(os.path.dirname(plan.path), new_name))
                if changed or now != plan.path:
                    r.done.append((plan.path, now))
            except (TagError, OSError) as e:
                r.failed.append((plan.path, str(e) if isinstance(e, TagError) else _why(e)))
        self._close_batch(r.batch)
        return r

    def _content(self, bid: int, pos: int, path: str, make, want_sha: str = "", old_time: float = 0) -> bool:
        """path's new bytes made by make(tmp) in a copy beside it, checked, the way back kept, then put in its place. False if nothing
        changed."""
        tmp = path + TMP
        st = os.stat(path)
        iid = self.db.execute("INSERT INTO items(batch, pos, path, tmp, state) VALUES(?,?,?,?, 'copying')", (bid, pos, path, tmp)).lastrowid
        try:
            _drop(tmp)
            make(tmp)
            _sync(tmp)
            with _Mapped(path) as old, _Mapped(tmp) as new:
                old_sha, new_sha = hashlib.sha256(old).hexdigest(), hashlib.sha256(new).hexdigest()
                if want_sha and new_sha != want_sha:
                    raise TagError("it couldn't be made again to the byte")
                back = None
                if old_sha != new_sha:
                    back = delta(old, new)
                    if _rebuilt_sha(new, back) != old_sha:
                        raise TagError("the way back couldn't be checked, so the file was left as it was")
                old_size, new_size = len(old), len(new)
        except BaseException:
            _drop(tmp)
            self.db.execute("DELETE FROM items WHERE id=?", (iid,))
            raise
        if back is None:
            _drop(tmp)
            self.db.execute("DELETE FROM items WHERE id=?", (iid,))
            return False
        self.db.execute("UPDATE items SET old_sha=?, old_size=?, new_sha=?, new_size=?, old_time=?, back=?, state='writing' WHERE id=?",
                        (old_sha, old_size, new_sha, new_size, st.st_mtime, back, iid))
        try:
            _swap(tmp, path)
        except BaseException as e:
            _drop(tmp)
            self.db.execute("DELETE FROM items WHERE id=?", (iid,))
            if isinstance(e, OSError):
                raise TagError(_why(e)) from e
            raise
        if old_time:            # undone: as it was, also when it was changed
            try:
                os.utime(path, (time.time(), old_time))
            except OSError:
                pass
        self.db.execute("UPDATE items SET state='done', tmp='' WHERE id=?", (iid,))
        return True

    def _rename(self, bid: int, pos: int, path: str, new_path: str) -> str:
        if path == new_path:
            return path
        if os.path.normcase(path) != os.path.normcase(new_path) and os.path.exists(new_path):
            raise TagError(f"there's a file named {os.path.basename(new_path)} there already")
        if not os.path.exists(path):
            raise TagError("it isn't there any more")
        sha = _sha(path)
        iid = self.db.execute("INSERT INTO items(batch, pos, path, new_path, old_sha, old_size, new_sha, new_size, state) "
                              "VALUES(?,?,?,?,?,?,?,?, 'writing')", (bid, pos, path, new_path, sha, os.path.getsize(path), sha, os.path.getsize(path))).lastrowid
        for wait in WAITS + (0,):
            try:
                os.rename(path, new_path)
                break
            except OSError as e:
                if wait and getattr(e, "winerror", None) in (5, 32, 33) and not (os.name == "nt" and _readonly(path)):
                    time.sleep(wait)
                    continue
                self.db.execute("DELETE FROM items WHERE id=?", (iid,))
                raise TagError(_why(e)) from e
        for ext in (".lrc", ".txt"):   # lyrics beside it go with it
            side, to = os.path.splitext(path)[0] + ext, os.path.splitext(new_path)[0] + ext
            if os.path.isfile(side) and not os.path.exists(to):
                try:
                    os.rename(side, to)
                except OSError:
                    pass
        self.db.execute("UPDATE items SET state='done' WHERE id=?", (iid,))
        return new_path

    # ---- undoing
    def undo(self, batch: int, progress=None, stop=None) -> Result:
        """Every file of that change as it was before, to the byte; itself a change that can be undone. A file changed elsewhere since is
        left alone and said."""
        what = (self.db.execute("SELECT what FROM batches WHERE id=?", (batch,)).fetchone() or ["the change"])[0]
        rows = self.db.execute("SELECT id, path, new_path, old_sha, new_sha, old_time, back FROM items WHERE batch=? AND state='done' "
                               "ORDER BY pos DESC, id DESC", (batch,)).fetchall()
        r = Result()
        r.batch = self.db.execute("INSERT INTO batches(at, what, state, undoes) VALUES(?,?, 'writing', ?)",
                                  (time.time(), ("Undo: " + what) if not what.startswith("Undo: ") else what[6:], batch)).lastrowid
        for i, (iid, path, new_path, old_sha, new_sha, old_time, back) in enumerate(rows):
            if stop is not None and stop():
                r.stopped = True
                break
            if progress is not None:
                progress(i, len(rows), new_path or path)
            self.db.execute("UPDATE items SET state='undoing' WHERE id=?", (iid,))
            try:
                if new_path:
                    if not os.path.exists(new_path):
                        raise TagError("it isn't there any more")
                    self._rename(r.batch, i, new_path, path)
                    r.done.append((new_path, path))
                else:
                    if _sha_or_none(path) != new_sha:
                        raise TagError("it has been changed since, so it was left as it is" if os.path.exists(path) else "it isn't there any more")
                    self._content(r.batch, i, path, lambda tmp, p=path, b=back: _rewrite(p, tmp, b), want_sha=old_sha, old_time=old_time)
                    r.done.append((path, path))
                self.db.execute("UPDATE items SET state='undone' WHERE id=?", (iid,))
            except (TagError, OSError) as e:
                self.db.execute("UPDATE items SET state='done' WHERE id=?", (iid,))
                r.failed.append((new_path or path, str(e) if isinstance(e, TagError) else _why(e)))
        left =self.db.execute("SELECT count(*) FROM items WHERE batch=? AND state='done'", (batch,)).fetchone()[0]
        self.db.execute("UPDATE batches SET state=? WHERE id=?", ("undone" if not left else "partly undone", batch))
        self._close_batch(r.batch)
        return r


def _rewrite(path: str, tmp: str, back: bytes):
    """tmp: the file as it was, made from path (as it is) and the way back"""
    with _Mapped(path) as new, open(tmp, "wb") as out:
        for piece in rebuild(new, back):
            out.write(piece)
