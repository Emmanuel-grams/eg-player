"""Music on your own server: Jellyfin, and OpenSubsonic (Navidrome, Gonic, Airsonic and the other Subsonic servers). No Qt in here:
the Server window (server_window.py), the music page and the tests use it.

Off until a server is added. Only that server is asked anything. The password is never kept: Jellyfin gives a token for it,
and a Subsonic server takes a salted hash of it; that is what's kept, in Windows' Credential Manager. Songs are fetched whole
into a cache on this PC before they play (the next one while one plays), as they are on the server; the cache keeps to its size.
A song heard to its half (or four minutes) is told to the server as played; nothing else is."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import secrets
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from ctypes import wintypes
from dataclasses import dataclass, field

from ..version import __version__

KINDS = {"jellyfin": "Jellyfin", "subsonic": "OpenSubsonic (Navidrome, Gonic, Airsonic…)"}
CLIENT = "Lyrelight"
TIMEOUT = 20
PAGE = 500


class ServerError(Exception):
    """In words for the listener"""


@dataclass
class Item:
    """An album, an artist, a playlist or a song on a server"""
    id: str
    kind: str                       # album, artist, playlist, song
    title: str
    artist: str = ""
    album: str = ""
    albumartist: str = ""
    year: int = 0
    track: int = 0
    disc: int = 0
    duration: float = 0.0
    codec: str = ""
    suffix: str = ""
    size: int = 0
    genre: str = ""
    count: int = 0                  # songs in it
    cover: str = ""                 # the server's id for its picture
    extra: dict = field(default_factory=dict)


# ---------------------------------------------------------------- where a server's secret is kept
class _Cred(ctypes.Structure):
    _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
                ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]


class Secrets:
    """Windows' Credential Manager (generic credentials named "Lyrelight server <id>"), or a dict in the tests"""

    def __init__(self, memory: dict | None = None):
        self.memory = memory

    @staticmethod
    def _name(sid: str) -> str:
        return f"Lyrelight server {sid}"

    def put(self, sid: str, user: str, secret: str):
        if self.memory is not None:
            self.memory[sid] = (user, secret)
            return
        blob = secret.encode("utf-16-le")
        buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
        c = _Cred(Type=1, TargetName=self._name(sid), CredentialBlobSize=len(blob), CredentialBlob=buf, Persist=2, UserName=user)
        if not ctypes.windll.advapi32.CredWriteW(ctypes.byref(c), 0):
            raise ServerError("Windows wouldn't keep the server's key")

    def get(self, sid: str) -> tuple[str, str] | None:
        if self.memory is not None:
            return self.memory.get(sid)
        p = ctypes.POINTER(_Cred)()
        if not ctypes.windll.advapi32.CredReadW(self._name(sid), 1, 0, ctypes.byref(p)):
            return None
        try:
            c = p.contents
            blob = ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize)
            return c.UserName or "", blob.decode("utf-16-le")
        finally:
            ctypes.windll.advapi32.CredFree(p)

    def drop(self, sid: str):
        if self.memory is not None:
            self.memory.pop(sid, None)
            return
        ctypes.windll.advapi32.CredDeleteW(self._name(sid), 1, 0)


# ---------------------------------------------------------------- what's said about an address
def address(text: str) -> str:
    """http(s)://host[:port][/path], without a / at the end; ServerError if it isn't one"""
    t = text.strip()
    if not re.match(r"^https?://", t, re.I):
        t = "http://" + t
    u = urllib.parse.urlsplit(t)
    if not u.hostname:
        raise ServerError("That isn't a server's address")
    return urllib.parse.urlunsplit((u.scheme.lower(), u.netloc, u.path.rstrip("/"), "", ""))


def is_local(url: str) -> bool:
    """On this PC or the home network (where plain http is what most servers have)"""
    h = (urllib.parse.urlsplit(url).hostname or "").lower()
    if h in ("localhost", "::1") or h.endswith((".local", ".lan", ".home", ".internal")):
        return True
    m = re.match(r"^(\d+)\.(\d+)\.\d+\.\d+$", h)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        return a in (10, 127) or (a == 192 and b == 168) or (a == 172 and 16 <= b <= 31) or (a == 169 and b == 254) or (a == 100 and 64 <= b <= 127)
    return "." not in h


def warning(url: str) -> str:
    """'' or what's worth knowing before connecting"""
    if url.lower().startswith("http://") and not is_local(url):
        return ("This address isn't https and isn't on your own network: what's sent to it, the key that stands for your "
                "password too, can be read on the way.")
    return ""


# ---------------------------------------------------------------- the servers
class Server:
    kind = ""

    def __init__(self, sid: str, url: str, user: str, secret: str, opener=None):
        self.sid, self.url, self.user, self.secret = sid, url, user, secret
        self._open = opener or urllib.request.build_opener()
        self.name = ""             # what the server calls itself, and its version

    def _get(self, url: str, data: bytes | None = None, headers: dict | None = None, raw: bool = False):
        req = urllib.request.Request(url, data=data, headers={"User-Agent": f"{CLIENT}/{__version__}", **(headers or {})})
        try:
            with self._open.open(req, timeout=TIMEOUT) as r:
                body = r.read()
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise ServerError("The server didn't accept the name or the password") from e
            raise ServerError(f"The server said {e.code} {e.reason}") from e
        except (urllib.error.URLError, OSError, ValueError) as e:
            why = getattr(e, "reason", e)
            raise ServerError(f"The server can't be reached ({why})") from e
        if raw:
            return body
        try:
            return json.loads(body.decode("utf-8") or "null")
        except ValueError as e:
            raise ServerError("The server's answer couldn't be read: is that the right address and kind?") from e

    def download(self, item: Item, to: str, cancel=lambda: False):
        """The song, as it is on the server, into the file `to` (written beside, then named)"""
        tmp = to + ".part"
        req = urllib.request.Request(self.stream_url(item), headers={"User-Agent": f"{CLIENT}/{__version__}", **self._auth_headers()})
        try:
            with self._open.open(req, timeout=TIMEOUT) as r, open(tmp, "wb") as f:
                kind = r.headers.get("Content-Type", "")
                if "json" in kind or "xml" in kind:
                    raise ServerError("The server sent an answer, not the song")
                while True:
                    if cancel():
                        raise ServerError("stopped")
                    b = r.read(1 << 18)
                    if not b:
                        break
                    f.write(b)
            if item.size and os.path.getsize(tmp) != item.size and not self.converts:
                raise ServerError("The song came incomplete")
            os.replace(tmp, to)
        except (urllib.error.URLError, OSError) as e:
            raise ServerError(f"The song couldn't be fetched ({getattr(e, 'reason', e)})") from e
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass

    def cover(self, cover: str, size: int = 160) -> bytes:
        """The picture's bytes, or b'' if there's none"""
        url = self.cover_url(cover, size)
        if not url:
            return b""
        try:
            return self._get(url, headers=self._auth_headers(), raw=True) or b""
        except ServerError:
            return b""

    converts = False
    def cover_url(self, cover: str, size: int = 360) -> str: return ""    # noqa: E301, E704
    def _auth_headers(self) -> dict: return {}               # noqa: E301, E704
    def stream_url(self, item: Item) -> str: raise NotImplementedError    # noqa: E301, E704


class Subsonic(Server):
    """OpenSubsonic and Subsonic servers: the REST API, JSON, a salted token for the password"""
    kind = "subsonic"

    @staticmethod
    def key_for(password: str) -> str:
        """What's kept instead of the password: a salt and md5(password + salt), as Subsonic's token login takes"""
        salt = secrets.token_hex(8)
        return salt + ":" + hashlib.md5((password + salt).encode("utf-8")).hexdigest()

    def _params(self, **kw) -> str:
        salt, token = (self.secret.split(":", 1) + [""])[:2]
        q = {"u": self.user, "t": token, "s": salt, "v": "1.16.1", "c": CLIENT, "f": "json"}
        q.update({k: v for k, v in kw.items() if v not in (None, "")})
        return urllib.parse.urlencode(q, doseq=True)

    def call(self, method: str, **kw) -> dict:
        d = self._get(f"{self.url}/rest/{method}?{self._params(**kw)}")
        r = (d or {}).get("subsonic-response") or {}
        if r.get("status") != "ok":
            e = r.get("error") or {}
            if e.get("code") in (40, 41, 44):
                raise ServerError("The server didn't accept the name or the password")
            raise ServerError(e.get("message") or "The server said no")
        return r

    def connect(self) -> str:
        r = self.call("ping")
        kind = r.get("type") or "Subsonic"
        self.name = " ".join(x for x in (kind[:1].upper() + kind[1:], r.get("serverVersion") or r.get("version") or "") if x)
        return self.name

    @staticmethod
    def _song(s: dict) -> Item:
        return Item(str(s.get("id")), "song", s.get("title") or "", s.get("artist") or "", s.get("album") or "",
                    s.get("displayAlbumArtist") or s.get("albumArtist") or s.get("artist") or "", int(s.get("year") or 0),
                    int(s.get("track") or 0), int(s.get("discNumber") or 0), float(s.get("duration") or 0), "",
                    (s.get("suffix") or "").lower(), int(s.get("size") or 0), s.get("genre") or "", 0, str(s.get("coverArt") or ""))

    @staticmethod
    def _album(a: dict) -> Item:
        return Item(str(a.get("id")), "album", a.get("name") or a.get("title") or "", a.get("artist") or "", "", a.get("artist") or "",
                    int(a.get("year") or 0), count=int(a.get("songCount") or 0), duration=float(a.get("duration") or 0),
                    genre=a.get("genre") or "", cover=str(a.get("coverArt") or ""))

    def albums(self) -> list[Item]:
        out, offset = [], 0
        while True:
            got = (self.call("getAlbumList2", type="alphabeticalByName", size=PAGE, offset=offset).get("albumList2") or {}).get("album") or []
            out += [self._album(a) for a in got]
            if len(got) < PAGE:
                return out
            offset += PAGE

    def artists(self) -> list[Item]:
        idx = (self.call("getArtists").get("artists") or {}).get("index") or []
        return [Item(str(a.get("id")), "artist", a.get("name") or "", count=int(a.get("albumCount") or 0), cover=str(a.get("coverArt") or ""))
                for i in idx for a in i.get("artist") or []]

    def artist_albums(self, item: Item) -> list[Item]:
        return [self._album(a) for a in (self.call("getArtist", id=item.id).get("artist") or {}).get("album") or []]

    def playlists(self) -> list[Item]:
        got = (self.call("getPlaylists").get("playlists") or {}).get("playlist") or []
        return [Item(str(p.get("id")), "playlist", p.get("name") or "", count=int(p.get("songCount") or 0),
                     duration=float(p.get("duration") or 0), cover=str(p.get("coverArt") or "")) for p in got]

    def songs(self, item: Item) -> list[Item]:
        if item.kind == "album":
            got = (self.call("getAlbum", id=item.id).get("album") or {}).get("song") or []
        elif item.kind == "playlist":
            got = (self.call("getPlaylist", id=item.id).get("playlist") or {}).get("entry") or []
        elif item.kind == "artist":
            return [s for a in self.artist_albums(item) for s in self.songs(a)]
        else:
            return [item]
        return [self._song(s) for s in got]

    def search(self, text: str) -> list[Item]:
        r = self.call("search3", query=text, songCount=100, albumCount=50, artistCount=20).get("searchResult3") or {}
        return ([Item(str(a.get("id")), "artist", a.get("name") or "", count=int(a.get("albumCount") or 0)) for a in r.get("artist") or []]
                + [self._album(a) for a in r.get("album") or []] + [self._song(s) for s in r.get("song") or []])

    def stream_url(self, item: Item) -> str:
        return f"{self.url}/rest/download?{self._params(id=item.id)}"      # the file as it is: never converted

    def cover_url(self, cover: str, size: int = 360) -> str:
        return f"{self.url}/rest/getCoverArt?{self._params(id=cover, size=size)}" if cover else ""

    def played(self, item: Item):
        self.call("scrobble", id=item.id, submission="true", time=int(time.time() * 1000))


class Jellyfin(Server):
    """Jellyfin: a token for the password, the user's own library"""
    kind = "jellyfin"

    def __init__(self, sid: str, url: str, user: str, secret: str, opener=None, device: str = ""):
        super().__init__(sid, url, user, secret, opener)
        token, _, uid = secret.partition("|")
        self.token, self.uid = token, uid
        self.device = device or hashlib.sha1(f"{sid}".encode()).hexdigest()[:16]

    def _auth(self, token: str = "") -> str:
        t = f', Token="{token}"' if token else ""
        return f'MediaBrowser Client="{CLIENT}", Device="Windows", DeviceId="{self.device}", Version="{__version__}"{t}'

    def _auth_headers(self) -> dict:
        return {"Authorization": self._auth(self.token)}

    def login(self, password: str) -> str:
        """The token for the name and password, kept as the secret ("token|user id")"""
        d = self._get(f"{self.url}/Users/AuthenticateByName", json.dumps({"Username": self.user, "Pw": password}).encode("utf-8"),
                      {"Content-Type": "application/json", "Authorization": self._auth()})
        token, uid = (d or {}).get("AccessToken") or "", ((d or {}).get("User") or {}).get("Id") or ""
        if not token or not uid:
            raise ServerError("The server didn't accept the name or the password")
        self.token, self.uid = token, uid
        self.secret = f"{token}|{uid}"
        return self.secret

    def api(self, path: str, **kw) -> dict:
        q = urllib.parse.urlencode({k: v for k, v in kw.items() if v not in (None, "")})
        return self._get(f"{self.url}{path}{'?' + q if q else ''}", headers=self._auth_headers()) or {}

    def connect(self) -> str:
        info = self.api("/System/Info")
        self.api(f"/Users/{self.uid}")                    # the token still counts
        self.name = " ".join(x for x in ("Jellyfin", info.get("Version") or "") if x)
        return self.name

    FIELDS = "Genres,ProductionYear,ChildCount,MediaSources,ParentId,DateCreated"

    def _song(self, s: dict) -> Item:
        src = (s.get("MediaSources") or [{}])[0]
        return Item(str(s.get("Id")), "song", s.get("Name") or "", "; ".join(s.get("Artists") or []) or s.get("AlbumArtist") or "",
                    s.get("Album") or "", s.get("AlbumArtist") or "", int(s.get("ProductionYear") or 0), int(s.get("IndexNumber") or 0),
                    int(s.get("ParentIndexNumber") or 0), (s.get("RunTimeTicks") or 0) / 1e7, "",
                    (src.get("Container") or "").lower().split(",")[0], int(src.get("Size") or 0), "; ".join(s.get("Genres") or []),
                    0, str(s.get("AlbumId") or s.get("Id")))

    def _album(self, a: dict) -> Item:
        return Item(str(a.get("Id")), "album", a.get("Name") or "", a.get("AlbumArtist") or "", "", a.get("AlbumArtist") or "",
                    int(a.get("ProductionYear") or 0), count=int(a.get("ChildCount") or 0), duration=(a.get("RunTimeTicks") or 0) / 1e7,
                    genre="; ".join(a.get("Genres") or []), cover=str(a.get("Id")))

    def _items(self, most: int = 0, **kw) -> list[dict]:
        """All of them, a page at a time (or the first `most`)"""
        out, start = [], 0
        while True:
            n = min(PAGE, most - len(out)) if most else PAGE
            got = self.api(f"/Users/{self.uid}/Items", Recursive="true", Fields=self.FIELDS, StartIndex=start, Limit=n, **kw).get("Items") or []
            out += got
            if len(got) < n or most and len(out) >= most:
                return out
            start += n

    def albums(self) -> list[Item]:
        return [self._album(a) for a in self._items(IncludeItemTypes="MusicAlbum", SortBy="SortName")]

    def artists(self) -> list[Item]:
        got = self.api("/Artists/AlbumArtists", UserId=self.uid, SortBy="SortName", Fields="ChildCount").get("Items") or []
        return [Item(str(a.get("Id")), "artist", a.get("Name") or "", count=int(a.get("ChildCount") or 0), cover=str(a.get("Id"))) for a in got]

    def artist_albums(self, item: Item) -> list[Item]:
        return [self._album(a) for a in self._items(IncludeItemTypes="MusicAlbum", AlbumArtistIds=item.id, SortBy="ProductionYear,SortName")]

    def playlists(self) -> list[Item]:
        got = self._items(IncludeItemTypes="Playlist", MediaTypes="Audio", SortBy="SortName")
        return [Item(str(p.get("Id")), "playlist", p.get("Name") or "", count=int(p.get("ChildCount") or 0),
                     duration=(p.get("RunTimeTicks") or 0) / 1e7, cover=str(p.get("Id"))) for p in got]

    def songs(self, item: Item) -> list[Item]:
        if item.kind == "album":
            got = self._items(ParentId=item.id, IncludeItemTypes="Audio", SortBy="ParentIndexNumber,IndexNumber,SortName")
        elif item.kind == "playlist":
            got = self.api(f"/Playlists/{item.id}/Items", UserId=self.uid, Fields=self.FIELDS).get("Items") or []
        elif item.kind == "artist":
            got = self._items(ArtistIds=item.id, IncludeItemTypes="Audio", SortBy="Album,ParentIndexNumber,IndexNumber")
        else:
            return [item]
        return [self._song(s) for s in got]

    def search(self, text: str) -> list[Item]:
        got = self._items(170, SearchTerm=text, IncludeItemTypes="MusicArtist,MusicAlbum,Audio")
        out = []
        for x in got:
            t = x.get("Type")
            if t == "MusicArtist":
                out.append(Item(str(x.get("Id")), "artist", x.get("Name") or ""))
            elif t == "MusicAlbum":
                out.append(self._album(x))
            elif t == "Audio":
                out.append(self._song(x))
        return out

    def stream_url(self, item: Item) -> str:
        q = urllib.parse.urlencode({"static": "true", "DeviceId": self.device})
        return f"{self.url}/Audio/{item.id}/stream?{q}"                    # the file as it is: never converted

    def cover_url(self, cover: str, size: int = 360) -> str:
        return f"{self.url}/Items/{cover}/Images/Primary?{urllib.parse.urlencode({'maxHeight': size, 'quality': 90})}" if cover else ""

    def played(self, item: Item):
        self._get(f"{self.url}/Users/{self.uid}/PlayedItems/{item.id}", b"", self._auth_headers())


def make(kind: str, sid: str, url: str, user: str, secret: str, opener=None) -> Server:
    return (Jellyfin if kind == "jellyfin" else Subsonic)(sid, url, user, secret, opener)


def add(kind: str, url: str, user: str, password: str, keep: Secrets, opener=None) -> tuple[Server, dict]:
    """A new server, tried: (it, what's kept in the settings); the password itself is forgotten here"""
    url = address(url)
    sid = secrets.token_hex(6)
    s = make(kind, sid, url, user, "", opener)
    if kind == "jellyfin":
        s.login(password)
    else:
        s.secret = Subsonic.key_for(password)
    s.connect()
    keep.put(sid, user, s.secret)
    return s, {"id": sid, "kind": kind, "url": url, "user": user, "name": s.name}


def load(saved: list[dict], keep: Secrets, opener=None) -> list[Server]:
    out = []
    for d in saved:
        got = keep.get(d.get("id", ""))
        if got is None:
            continue
        s = make(d.get("kind", "subsonic"), d["id"], d.get("url", ""), d.get("user", "") or got[0], got[1], opener)
        s.name = d.get("name", "")
        out.append(s)
    return out


# ---------------------------------------------------------------- songs fetched to play
class Cache:
    """Songs from servers, fetched whole into a folder before they play; the oldest go when it's over its size"""

    def __init__(self, folder: str, most_bytes: int, ready=lambda path: None, failed=lambda path, why: None):
        self.folder = folder
        self.most = most_bytes
        self.ready, self.failed = ready, failed
        self._want: list[tuple[str, Server, Item]] = []
        self._busy: set[str] = set()
        self._cond = threading.Condition()
        self._stop = False
        self.items: dict[str, tuple[Server, Item]] = {}       # path -> where it's from
        os.makedirs(folder, exist_ok=True)
        self._thread = threading.Thread(target=self._work, daemon=True)
        self._thread.start()

    def path(self, s: Server, item: Item) -> str:
        ext = re.sub(r"[^a-z0-9]", "", item.suffix.lower())[:8] or "bin"
        name = hashlib.sha1(f"{s.sid}|{item.id}".encode("utf-8")).hexdigest()[:20]
        p = os.path.join(self.folder, f"{name}.{ext}")
        self.items[os.path.normcase(p)] = (s, item)
        return p

    def has(self, path: str) -> bool:
        return os.path.normcase(os.path.dirname(os.path.abspath(path))) == os.path.normcase(os.path.abspath(self.folder))

    def want(self, path: str, first: bool = True):
        key = os.path.normcase(path)
        src = self.items.get(key)
        if src is None or os.path.exists(path) or key in self._busy:
            return
        with self._cond:
            self._want = [w for w in self._want if os.path.normcase(w[0]) != key]
            self._want.insert(0 if first else len(self._want), (path, *src))
            self._cond.notify()

    def _work(self):
        while True:
            with self._cond:
                while not self._want and not self._stop:
                    self._cond.wait()
                if self._stop:
                    return
                path, s, item = self._want.pop(0)
                self._busy.add(os.path.normcase(path))
            try:
                if not os.path.exists(path):
                    self._make_room(item.size)
                    s.download(item, path, lambda: self._stop)
                self.ready(path)
            except ServerError as e:
                if not self._stop:
                    self.failed(path, str(e))
            finally:
                self._busy.discard(os.path.normcase(path))

    def _make_room(self, need: int):
        """The songs played longest ago go until there's room (the page touches a song when it plays); the two played last stay:
        the one playing and the one before it, which may still be heard while the next begins"""
        files = []
        for n in os.listdir(self.folder):
            p = os.path.join(self.folder, n)
            try:
                st = os.stat(p)
            except OSError:
                continue
            if os.path.isfile(p) and not n.endswith(".part"):
                files.append((st.st_mtime, st.st_size, p))
        total = sum(f[1] for f in files) + need
        for _, size, p in sorted(files)[:-2]:
            if total <= self.most:
                break
            try:
                os.remove(p)
                total -= size
            except OSError:
                pass

    def size(self) -> int:
        return sum(e.stat().st_size for e in os.scandir(self.folder) if e.is_file())

    def clear(self):
        with self._cond:
            self._want.clear()
        for n in os.listdir(self.folder):
            try:
                os.remove(os.path.join(self.folder, n))
            except OSError:
                pass

    def stop(self):
        with self._cond:
            self._stop = True
            self._want.clear()
            self._cond.notify_all()


def drop_folder(folder: str):
    shutil.rmtree(folder, ignore_errors=True)
