"""MusicBrainz, the Cover Art Archive and AcoustID: albums recognised, their covers found. No Qt in here.

Off until switched on in Settings, and used only when asked, in the tag editor. What goes out: the album's name and artist to
musicbrainz.org; a release's id to coverartarchive.org; a sound's fingerprint and length to acoustid.org, with the listener's own key.
Lyrelight names itself as Lyrelight, its version and the project's page; never who's listening. MusicBrainz is asked once a second at
most, AcoustID three times; what came back is kept, so asking again sends nothing."""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from ..version import DEFAULT_UPDATE_SOURCE, __version__

MB = "https://musicbrainz.org/ws/2"
CAA = "https://coverartarchive.org"
ACOUSTID = "https://api.acoustid.org/v2/lookup"
AGENT = f"Lyrelight/{__version__} ( https://github.com/{DEFAULT_UPDATE_SOURCE} )"
GAP = {"mb": 1.05, "acoustid": 0.34, "caa": 0.2}       # seconds between two requests to each
KEEP = {"search": 30 * 86400, "release": 365 * 86400, "cover": 365 * 86400, "acoustid": 90 * 86400}
NO_WORK = re.compile(r"\s*\((live|remaster(ed)?|demo|instrumental|edit)\b.*\)\s*$", re.I)


class OnlineError(Exception):
    """In words for the listener"""


@dataclass
class Track:
    disc: int
    number: int
    title: str
    artist: str
    length: float                   # seconds, 0 if not known
    recording: str = ""
    work: str = ""
    composers: list = field(default_factory=list)
    lyricists: list = field(default_factory=list)
    conductor: str = ""
    performers: list = field(default_factory=list)   # (instrument or role, name)


@dataclass
class Release:
    id: str
    title: str
    artist: str
    date: str = ""
    country: str = ""
    tracks: int = 0
    formats: str = ""
    label: str = ""
    score: int = 0
    group: str = ""
    artist_ids: list = field(default_factory=list)
    media: list = field(default_factory=list)        # [[Track]] by disc
    cover: bool = False                               # the Cover Art Archive has a front cover

    @property
    def year(self) -> str:
        return self.date[:4]

    def all_tracks(self) -> list[Track]:
        return [t for disc in self.media for t in disc]


def _credit(ac) -> str:
    """'Anne & Bob', as the release credits them"""
    return "".join((c.get("name") or (c.get("artist") or {}).get("name", "")) + c.get("joinphrase", "") for c in ac or [] if isinstance(c, dict))


def _lucene(text: str) -> str:
    return '"' + re.sub(r'([+\-&|!(){}\[\]^"~*?:\\/])', r"\\\1", text.strip()) + '"'


class Online:
    def __init__(self, cache_file: str, mb: str = "", caa: str = "", acoustid: str = ""):
        self.mb, self.caa, self.acoustid_url = mb or MB, caa or CAA, acoustid or ACOUSTID
        self.db = sqlite3.connect(cache_file, timeout=10, isolation_level=None, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS kept(key TEXT PRIMARY KEY, at REAL, body BLOB)")
        self._lock = threading.Lock()
        self._last: dict[str, float] = {}
        self.sent = 0               # requests that went out (tests: kept ones send nothing)

    def close(self):
        self.db.close()

    # ---------------------------------------------------------------- asking, politely
    def _get(self, url: str, kind: str, keep: str, data: bytes | None = None, binary: bool = False):
        key = hashlib.sha1((url + "\n" + (data or b"").decode("latin-1")).encode("utf-8", "replace")).hexdigest()
        row = self.db.execute("SELECT at, body FROM kept WHERE key=?", (key,)).fetchone()
        if row and time.time() - row[0] < KEEP[keep]:
            return row[1] if binary else json.loads(row[1])
        body = self._fetch(url, kind, data, binary)
        if body is not None or binary:
            self.db.execute("INSERT OR REPLACE INTO kept VALUES(?,?,?)", (key, time.time(), body if binary else json.dumps(body)))
        return body

    def _fetch(self, url: str, kind: str, data: bytes | None, binary: bool):
        headers = {"User-Agent": AGENT, "Accept": "*/*" if binary else "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        for attempt in range(4):
            with self._lock:                  # one at a time, with the gap the service asks for
                wait = self._last.get(kind, 0) + GAP[kind] - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                self._last[kind] = time.monotonic()
                self.sent += 1
            try:
                with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=20) as r:
                    raw = r.read(40 << 20)
                return raw if binary else json.loads(raw.decode("utf-8"))
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return None
                if e.code in (429, 503) and attempt < 3:     # too fast for it: slower
                    time.sleep(1.5 * (attempt + 1))
                    continue
                if e.code in (400, 401, 403) and kind == "acoustid":
                    raise OnlineError("AcoustID didn't take the key: check it in Settings, Music, Online") from e
                raise OnlineError(f"{_host(url)} answered {e.code}") from e
            except (urllib.error.URLError, OSError, TimeoutError) as e:
                if attempt < 1:
                    time.sleep(1.0)
                    continue
                raise OnlineError(f"{_host(url)} can't be reached: is the PC online?") from e
            except ValueError as e:
                raise OnlineError(f"{_host(url)} answered something Lyrelight can't read") from e
        raise OnlineError(f"{_host(url)} is busy: try again in a while")

    # ---------------------------------------------------------------- MusicBrainz
    def search(self, album: str, artist: str = "", tracks: int = 0) -> list[Release]:
        """Releases that may be this album, best first"""
        if not album.strip():
            raise OnlineError("Type the album's name to look for")
        q = f"release:{_lucene(album)}" + (f" AND artist:{_lucene(artist)}" if artist.strip() else "")
        if tracks:
            q += f" AND (tracks:{tracks} OR tracksmedium:{tracks})"
        got = self._get(f"{self.mb}/release?query={urllib.parse.quote(q)}&fmt=json&limit=25", "mb", "search") or {}
        out = []
        for r in got.get("releases", []):
            media = r.get("media") or []
            out.append(Release(r.get("id", ""), r.get("title", ""), _credit(r.get("artist-credit")), r.get("date", ""), r.get("country", ""),
                               int(r.get("track-count") or sum(m.get("track-count", 0) for m in media)),
                               ", ".join(dict.fromkeys(m.get("format", "") for m in media if m.get("format"))),
                               ", ".join(dict.fromkeys(li.get("label", {}).get("name", "") for li in r.get("label-info") or [] if li.get("label"))),
                               int(r.get("score") or 0), (r.get("release-group") or {}).get("id", "")))
        if tracks:     # the right number of songs first, then the score
            out.sort(key=lambda x: (x.tracks != tracks, -x.score))
        return out

    def release(self, mbid: str) -> Release:
        """Everything about one release: its discs and tracks, who wrote, played and conducted"""
        inc = "recordings+artist-credits+labels+release-groups+media+work-rels+work-level-rels+artist-rels+recording-level-rels"
        r = self._get(f"{self.mb}/release/{urllib.parse.quote(mbid)}?inc={inc}&fmt=json", "mb", "release")
        if not r:
            raise OnlineError("MusicBrainz doesn't know that release any more")
        rel = Release(r.get("id", mbid), r.get("title", ""), _credit(r.get("artist-credit")), r.get("date", ""), r.get("country", ""),
                      group=(r.get("release-group") or {}).get("id", ""),
                      artist_ids=[c.get("artist", {}).get("id", "") for c in r.get("artist-credit") or [] if isinstance(c, dict)],
                      cover=bool((r.get("cover-art-archive") or {}).get("front")))
        rel.label = ", ".join(dict.fromkeys(li.get("label", {}).get("name", "") for li in r.get("label-info") or [] if li.get("label")))
        whole = _people(r.get("relations") or [])
        for m in r.get("media") or []:
            disc = []
            for t in m.get("tracks") or []:
                rec = t.get("recording") or {}
                ppl = _people(rec.get("relations") or [])
                work, comp, lyr = "", [], []
                for rel_ in rec.get("relations") or []:
                    if rel_.get("target-type") == "work" and rel_.get("type") == "performance":
                        w = rel_.get("work") or {}
                        work = work or w.get("title", "")
                        wp = _people(w.get("relations") or [])
                        comp += wp["composer"]
                        lyr += wp["lyricist"]
                tr = Track(int(m.get("position") or 1), int(t.get("position") or 0), t.get("title") or rec.get("title", ""),
                           _credit(t.get("artist-credit") or rec.get("artist-credit")), (t.get("length") or rec.get("length") or 0) / 1000,
                           rec.get("id", ""), work, list(dict.fromkeys(comp)), list(dict.fromkeys(lyr)),
                           (ppl["conductor"] or whole["conductor"] or [""])[0], ppl["performers"] or whole["performers"])
                disc.append(tr)
            rel.media.append(disc)
        rel.tracks = sum(len(d) for d in rel.media)
        return rel

    def cover(self, mbid: str, size: int = 1200) -> bytes | None:
        """The front cover from the Cover Art Archive, None if it has none"""
        data = self._get(f"{self.caa}/release/{urllib.parse.quote(mbid)}/front-{size}", "caa", "cover", binary=True)
        return data or None

    # ---------------------------------------------------------------- AcoustID
    def recognise(self, key: str, path: str, ffmpeg: str) -> list[tuple[float, str, list[str]]]:
        """What this sound is: [(score, recording id, [release ids])], best first. Needs the listener's own key."""
        if not key.strip():
            raise OnlineError("Recognising by sound needs your own AcoustID key (Settings, Music, Online)")
        seconds, fp = fingerprint(path, ffmpeg)
        body = urllib.parse.urlencode({"client": key.strip(), "duration": int(round(seconds)), "fingerprint": fp, "meta": "recordings releaseids",
                                       "format": "json"}).encode("ascii")
        got = self._get(self.acoustid_url, "acoustid", "acoustid", data=body) or {}
        if got.get("status") != "ok":
            msg = (got.get("error") or {}).get("message", "")
            raise OnlineError("AcoustID didn't take the key: check it in Settings, Music, Online" if "key" in msg.lower() or "client" in msg.lower()
                              else f"AcoustID: {msg or 'no answer'}")
        out = []
        for res in got.get("results") or []:
            for rec in res.get("recordings") or []:
                out.append((float(res.get("score") or 0), rec.get("id", ""), [r.get("id", "") for r in rec.get("releases") or [] if r.get("id")]))
        out.sort(key=lambda x: -x[0])
        return out


def _people(relations) -> dict[str, list]:
    """Who did what, from MusicBrainz' relations to artists"""
    out = {"composer": [], "lyricist": [], "conductor": [], "performers": []}
    for r in relations:
        if r.get("target-type") != "artist":
            continue
        name = (r.get("artist") or {}).get("name", "")
        kind = r.get("type", "")
        if not name:
            continue
        if kind in ("composer", "writer"):
            out["composer"].append(name)
        elif kind in ("lyricist", "librettist"):
            out["lyricist"].append(name)
        elif kind == "conductor":
            out["conductor"].append(name)
        elif kind in ("instrument", "vocal", "performer", "performing orchestra", "chorus master"):
            role = ", ".join(r.get("attributes") or []) or {"vocal": "voice", "performing orchestra": "orchestra"}.get(kind, "")
            out["performers"].append((role, name))
    return out


def _host(url: str) -> str:
    return urllib.parse.urlsplit(url).hostname or url


def fingerprint(path: str, ffmpeg: str) -> tuple[float, str]:
    """(seconds, Chromaprint fingerprint as AcoustID wants it), made by FFmpeg from the first two minutes"""
    flags = 0x08000000 if os.name == "nt" else 0
    r = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-t", "120", "-ac", "2", "-f", "chromaprint", "-fp_format", "base64", "-"],
                       capture_output=True, timeout=120, creationflags=flags)
    fp = r.stdout.decode("ascii", "replace").strip()
    if r.returncode != 0 or not fp:
        raise OnlineError("Its sound couldn't be read for a fingerprint")
    seconds = 0.0
    try:
        import mutagen
        seconds = float(mutagen.File(path).info.length)
    except Exception:
        pass
    if seconds <= 0:      # decoded to the end, to know
        p = subprocess.run([ffmpeg, "-v", "info", "-i", path, "-f", "null", "-"], capture_output=True, timeout=300, creationflags=flags)
        m = re.findall(rb"time=(\d+):(\d+):(\d+\.?\d*)", p.stderr) or []
        if m:
            h, mi, sec = m[-1]
            seconds = int(h) * 3600 + int(mi) * 60 + float(sec)
    return seconds, fp


# ---------------------------------------------------------------------- which file is which track
def match(files: list[tuple[str, dict, float]], rel: Release) -> list[tuple[int, Track | None, float]]:
    """files: (path, its tags, its length). For each file: (index, the track it is, how sure, 0 to 1). By disc and track number where
    they fit, else by title and length."""
    tracks = rel.all_tracks()
    out: list[tuple[int, Track | None, float]] = []
    by_number = {(t.disc, t.number): t for t in tracks}
    used: set[int] = set()

    def num(v):
        m = re.match(r"\s*(\d+)", str(v or ""))
        return int(m.group(1)) if m else 0

    def sure(path, tags, length, t):
        a = (tags.get("title") or os.path.splitext(os.path.basename(path))[0]).lower()
        name = difflib.SequenceMatcher(None, a, t.title.lower()).ratio()
        if t.title.lower() in os.path.basename(path).lower():
            name = max(name, .9)
        near = 1.0 if not (length and t.length) else max(0.0, 1 - abs(length - t.length) / 10)
        return .6 * name + .4 * near
    numbered = all(num(tags.get("track")) for _, tags, _ in files) and len({(num(tags.get("disc")) or 1, num(tags.get("track"))) for _, tags, _ in files}) == len(files)
    for i, (path, tags, length) in enumerate(files):
        t = by_number.get((num(tags.get("disc")) or 1, num(tags.get("track")))) if numbered else None
        if t is not None:
            out.append((i, t, max(.5, sure(path, tags, length, t))))
            used.add(id(t))
        else:
            out.append((i, None, 0.0))
    for k, (i, t, s) in enumerate(out):        # the rest: the most alike one left
        if t is not None:
            continue
        path, tags, length = files[i]
        best = max(((sure(path, tags, length, x), x) for x in tracks if id(x) not in used), key=lambda p: p[0], default=(0.0, None))
        if best[1] is not None and best[0] >= .45:
            used.add(id(best[1]))
            out[k] = (i, best[1], best[0])
    return out


def tags_for(rel: Release, t: Track, what: set[str]) -> dict:
    """The editor's fields from a track of a release. what: 'names' (titles, artists, album, numbers, year), 'people' (composer, work,
    conductor, performers), 'ids' (MusicBrainz ids)"""
    out: dict[str, str] = {}
    discs = len(rel.media)
    if "names" in what:
        out.update(title=t.title, artist=t.artist, album=rel.title, albumartist=rel.artist,
                   track=str(t.number), tracks=str(len(rel.media[t.disc - 1]) if 0 < t.disc <= discs else ""), year=rel.year)
        if discs > 1:
            out.update(disc=str(t.disc), discs=str(discs))
        out["compilation"] = "1" if rel.artist.lower() in ("various artists", "various") else ""
    if "people" in what:
        if t.composers:
            out["composer"] = "; ".join(t.composers)
        if t.lyricists:
            out["lyricist"] = "; ".join(t.lyricists)
        if t.work and NO_WORK.sub("", t.work).lower() != t.title.lower():
            out["work"] = NO_WORK.sub("", t.work)
        if t.conductor:
            out["conductor"] = t.conductor
        if t.performers:
            out["performers"] = "\n".join(f"{name} ({role})" if role else name for role, name in t.performers)
    if "ids" in what:
        out.update(mb_track=t.recording, mb_album=rel.id, mb_releasegroup=rel.group, mb_albumartist=next((x for x in rel.artist_ids if x), ""))
    return {k: v for k, v in out.items() if v is not None}
