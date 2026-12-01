"""What can be played besides a file: web links and discs; and playlist files, which name either.

Links and lists come from elsewhere, so they are read with care: only the kinds of address below are opened, never mpv's
own special ones; a list can't make Windows talk to another computer's shared folders; and nothing in a list is run.
"""
from __future__ import annotations

import ctypes
import os
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit
from xml.etree import ElementTree

from . import paths

LINKS = ("http", "https", "rtsp", "rtsps", "rtmp", "rtmps")
PLAYLISTS = ("m3u8", "m3u", "pls", "xspf")
MOST_ENTRIES = 10000
_MOST_BYTES = 8 << 20
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_titles: dict[str, str] = {}  # what a playlist or a stream calls a link


# ------------------------------------------------------------------------------------------- kinds
def is_link(s: str) -> bool:
    return bool(s) and s.split("://", 1)[0].lower() in LINKS and "://" in s


def is_disc(s: str) -> bool:
    return bool(s) and s.startswith("disc:")


def is_file(s: str) -> bool:
    """An ordinary file (or the name of one that's gone)."""
    return bool(s) and not is_link(s) and not is_disc(s)


def is_playlist(s: str) -> bool:
    return is_file(s) and Path(s).suffix.lower().lstrip(".") in PLAYLISTS


def on_network(path: str) -> bool:
    root = os.path.splitdrive(path)[0]
    return root.startswith("\\\\") or ctypes.windll.kernel32.GetDriveTypeW(root + "\\") == 4


def exists(s: str) -> bool:
    """Whether it can be opened, as far as that can be told without opening it."""
    if is_link(s):
        return True
    return os.path.exists(disc_parts(s)[3] if is_disc(s) else s)


def there(s: str) -> bool:
    """The same for lists of things: a network drive that's off would hold everything up, so it isn't asked."""
    if is_link(s):
        return True
    path = disc_parts(s)[3] if is_disc(s) else s
    return on_network(path) or os.path.exists(path)


def set_title(s: str, text: str) -> None:
    text = " ".join("".join(c if c.isprintable() else " " for c in text).split())[:200]
    if text and is_link(s):
        if len(_titles) > 20000:
            _titles.clear()
        _titles[s] = text


def title(s: str) -> str:
    """Its name for people."""
    if is_disc(s):
        kind, _title, label, device = disc_parts(s)
        what, name = "Blu-ray" if kind == "bd" else "DVD", label or os.path.basename(device.rstrip("\\")) or device
        return name if what.lower() in name.lower() else f"{what}  {name}"
    if is_link(s):
        if s in _titles:
            return _titles[s]
        u = urlsplit(s)
        last = unquote(u.path.rstrip("/").rsplit("/", 1)[-1])
        stem = os.path.splitext(last)[0] if Path(last).suffix.lower().lstrip(".") in (paths.VIDEO_EXTS | paths.AUDIO_EXTS | {"m3u8", "mpd"}) else last
        return stem or (u.hostname or s)
    return os.path.splitext(os.path.basename(s))[0]


def full_name(s: str) -> str:
    """For window titles: files with their ending."""
    return os.path.basename(s) if is_file(s) else title(s)


def place(s: str) -> str:
    """Where it is, in short: the folder's name, or the website's."""
    if is_link(s):
        return urlsplit(s).hostname or ""
    if is_disc(s):
        return disc_parts(s)[3]
    return os.path.basename(os.path.dirname(s))


def file_stem(s: str) -> str:
    """A name that can be used for a file made from it."""
    name = title(s)
    return (re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" ._") or "video")[:120] if not is_file(s) else name


# ------------------------------------------------------------------------------------------- links
def clean_link(text: str) -> str:
    """The link in a piece of text somebody typed or pasted, or "" if it isn't one that can be opened."""
    text = (text or "").strip().strip('"<>').strip()
    text = text.splitlines()[0].strip() if text else ""
    if not text or len(text) > 4096 or any(ord(c) < 32 or ord(c) == 127 for c in text):
        return ""
    if not _SCHEME.match(text):
        if not re.match(r"^[\w-]+(\.[\w-]+)+(:\d+)?/\S+$", text) or re.match(r"^[A-Za-z]:", text):
            return ""
        text = "https://" + text
    try:
        u = urlsplit(text)
        if u.scheme.lower() not in LINKS or not u.hostname or re.search(r"\s", u.netloc):
            return ""
        u.port  # raises when it isn't a number
    except ValueError:
        return ""
    return urlunsplit((u.scheme.lower(), u.netloc, u.path, u.query, u.fragment)).replace(" ", "%20")


def dropped(data) -> list[str]:
    """The files and links in what was dropped (a QMimeData)."""
    out = []
    for u in data.urls():
        if u.isLocalFile():
            out.append(u.toLocalFile())
        elif link := clean_link(u.toString()):
            out.append(link)
    return out


# ------------------------------------------------------------------------------------------- discs (see discs.py)
def disc_name(kind: str, number: str, label: str, device: str) -> str:
    return f"disc:{kind}:{number}:{re.sub('[:]', ' ', label)}:{device}"


def disc_parts(s: str) -> tuple[str, str, str, str]:
    """Kind ("dvd", "bd"), title number or "longest", label, and the drive, folder or image."""
    parts = (s.split(":", 4) + ["", "", "", "", ""])[1:5]
    return parts[0], parts[1], parts[2], parts[3]


def target(s: str) -> tuple[str, dict[str, str]]:
    """What mpv is asked to open, with options for this one file."""
    if is_link(s):
        return s, {"access-references": "no", "network-timeout": "20"}
    if is_disc(s):
        kind, number, _label, device = disc_parts(s)
        return (f"{'bd' if kind == 'bd' else 'dvd'}://{number.partition('@')[0]}",
                {"bluray-device" if kind == "bd" else "dvd-device": f"%{len(device.encode('utf-8', 'replace'))}%{device}"})
    return s, {}


# ------------------------------------------------------------------------------------------- playlist files
class NotAPlaylist(ValueError):
    pass


def _decode(data: bytes) -> str:
    for bom, name in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if data.startswith(bom):
            return data.decode(name, "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


def _share(path: str) -> str:
    return os.path.normcase(os.path.splitdrive(os.path.abspath(path))[0])


def _entry(text: str, base: str, home: str) -> str:
    """One line of a list as something to play, or ""."""
    text = text.strip().strip('"')
    if not text or len(text) > 4096 or any(ord(c) < 32 for c in text):
        return ""
    if _SCHEME.match(text):
        if not text.lower().startswith("file://"):
            return clean_link(text)
        u = urlsplit(text)
        if u.netloc and u.netloc.lower() != "localhost":
            return ""  # another computer
        text = unquote(u.path).lstrip("/")
    path = text.replace("/", "\\")
    if path.startswith(("\\\\?\\", "\\\\.\\")):
        return ""
    if re.match(r"^[A-Za-z]:(?![\\])", path) or (":" in path[2:]) or (":" in path[:2] and not re.match(r"^[A-Za-z]:", path)):
        return ""  # no streams or devices
    path = os.path.normpath(os.path.join(base, path))
    # another computer's shared folder would be told who's asking (Windows signs in by itself), so only the list's own
    if path.startswith("\\\\") and _share(path) != home:
        return ""
    return path if paths.is_media_file(path) else ""


def read_playlist(path: str) -> tuple[list[str], int]:
    """What a list names, in its order, and how many entries were left out (not there, or nothing to play)."""
    try:
        with open(path, "rb") as f:
            data = f.read(_MOST_BYTES + 1)
    except OSError as e:
        raise NotAPlaylist(f"The playlist can't be read: {e.strerror or e}") from e
    if len(data) > _MOST_BYTES:
        raise NotAPlaylist("The playlist is too large.")
    text = _decode(data)
    kind = Path(path).suffix.lower().lstrip(".")
    raw: list[tuple[str, str]] = []
    if kind == "xspf" or text.lstrip()[:5].lower() == "<?xml":
        raw = _xspf(text)
    elif kind == "pls" or text.lstrip()[:10].lower() == "[playlist]":
        raw = _pls(text)
    else:
        if "#EXT-X-" in text[:200000]:
            raise NotAPlaylist("stream")  # not a list of videos: one video in pieces
        name = ""
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("#"):
                if line.upper().startswith("#EXTINF:"):
                    name = line.split(",", 1)[1] if "," in line else ""
            elif line:
                raw.append((line, name))
                name = ""
    folder, home = os.path.dirname(os.path.abspath(path)), _share(path)
    out, left = [], 0
    for text, name in raw[:MOST_ENTRIES]:
        item = _entry(text, folder, home)
        if not item or (is_file(item) and not os.path.isfile(item)):
            left += 1
            continue
        if name:
            set_title(item, name)
        out.append(item)
    return out, left + max(0, len(raw) - MOST_ENTRIES)


def _pls(text: str) -> list[tuple[str, str]]:
    files: dict[int, str] = {}
    names: dict[int, str] = {}
    for line in text.splitlines():
        m = re.match(r"^\s*(File|Title)(\d{1,6})\s*=\s*(.*)$", line, re.I)
        if m:
            (files if m[1].lower() == "file" else names)[int(m[2])] = m[3].strip()
    return [(files[n], names.get(n, "")) for n in sorted(files)]


def _xspf(text: str) -> list[tuple[str, str]]:
    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise NotAPlaylist("The playlist contains things a playlist has no use for.")
    try:
        root = ElementTree.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", text))
    except (ElementTree.ParseError, RecursionError, ValueError) as e:
        raise NotAPlaylist("The playlist is damaged.") from e
    out = []
    for track in root.iter():
        if track.tag.rsplit("}", 1)[-1] == "track":
            got = {c.tag.rsplit("}", 1)[-1]: (c.text or "").strip() for c in track}
            if got.get("location"):
                where = got["location"]
                out.append((where if _SCHEME.match(where) else unquote(where), got.get("title", "")))
    return out


def write_playlist(path: str, items: list[str], lengths: dict[str, float] | None = None) -> int:
    """Returns how many entries it has (discs can't be in a list)."""
    folder = os.path.dirname(os.path.abspath(path))
    lines, n = ["#EXTM3U"], 0
    for s in items:
        if is_disc(s):
            continue
        where = s
        if is_file(s):
            where = os.path.abspath(s)
            try:
                rel = os.path.relpath(where, folder)
                if not rel.startswith(".."):
                    where = rel.replace("\\", "/")  # a list in the same place as its videos can move with them
            except ValueError:
                pass  # another drive
        if where.startswith("#"):
            where = "./" + where
        sec = int((lengths or {}).get(s) or 0)
        lines += [f"#EXTINF:{sec if sec > 0 else -1},{' '.join(title(s).split())}", where]
        n += 1
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", errors="surrogatepass", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, path)
    return n
