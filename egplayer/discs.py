"""DVDs and Blu-rays: in a drive, as a folder, or as an image file. Only discs without copy protection are played.
Protected ones are recognised here, by reading the disc like any other files, and refused before the video engine sees
them; nothing is ever decrypted.

The libraries that read discs can crash on damaged ones. So a disc is tried in a process of its own first (check), and
the player opens it only when that one came through."""
from __future__ import annotations

import ctypes
import os
import struct
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from . import sources

SECTOR = 2048
IMAGES = ("iso", "img", "udf")


class DiscError(Exception):
    pass


@dataclass(slots=True)
class Disc:
    kind: str       # "dvd" or "bd"
    device: str     # what the video engine opens: a drive, a folder or an image
    label: str
    serial: str = ""

    def name(self, number: str = "longest") -> str:
        return sources.disc_name(self.kind, f"{number}@{self.serial}" if self.serial else number, self.label, self.device)


def is_image(path: str) -> bool:
    return Path(path).suffix.lower().lstrip(".") in IMAGES


def of(name: str) -> Disc:
    """The disc a name from Disc.name() stands for."""
    kind, number, label, device = sources.disc_parts(name)
    return Disc(kind, device, label, number.partition("@")[2])


# ------------------------------------------------------------------------------------------- drives
def optical_drives() -> list[str]:
    """Their letters only: asking for the disc in them can take seconds."""
    k = ctypes.windll.kernel32
    bits = k.GetLogicalDrives()
    return [f"{chr(65 + i)}:\\" for i in range(26) if bits >> i & 1 and k.GetDriveTypeW(f"{chr(65 + i)}:\\") == 5]


def _volume(root: str) -> tuple[str, str]:
    label, serial = ctypes.create_unicode_buffer(261), ctypes.c_ulong()
    k = ctypes.windll.kernel32
    old = k.SetErrorMode(1)  # no "insert a disc" message
    try:
        if not k.GetVolumeInformationW(root, label, 261, ctypes.byref(serial), None, None, None, 0):
            return "", ""
    finally:
        k.SetErrorMode(old)
    return label.value.strip(), f"{serial.value:08X}"


# ------------------------------------------------------------------------------------------- finding out what it is
def look(path: str) -> Disc | None:
    """The disc that's here, or None. Raises DiscError for one that's protected or can't be read."""
    if os.path.isfile(path):
        return _look_image(path) if is_image(path) else None
    if not os.path.isdir(path):
        return None
    root = os.path.abspath(path)
    if os.path.basename(root).upper() in ("VIDEO_TS", "BDMV"):
        root = os.path.dirname(root)
    drive, rest = os.path.splitdrive(root)
    on_drive = rest in ("", "\\") and bool(drive)
    label, serial = _volume(drive + "\\") if on_drive else (os.path.basename(root), "")
    if os.path.isfile(os.path.join(root, "VIDEO_TS", "VIDEO_TS.IFO")):
        disc = Disc("dvd", root, label, serial)
        _dvd_indexes(os.path.join(root, "VIDEO_TS"))
        if _dvd_protected(os.path.join(root, "VIDEO_TS"), 8 if on_drive else 24):
            raise DiscError("protected")
        return disc
    if os.path.isdir(os.path.join(root, "BDMV", "PLAYLIST")):
        if os.path.isdir(os.path.join(root, "AACS")) or os.path.isdir(os.path.join(root, "BDSVM")):
            raise DiscError("protected")
        _bd_indexes(os.path.join(root, "BDMV"))
        return Disc("bd", root, label, serial)
    return None


# ------------------------------------------------------------------------------------------- damaged ones
def _dvd_indexes(folder: str) -> None:
    """Raises DiscError when an index is cut short or points outside itself."""
    try:
        for name in sorted(os.listdir(folder))[:400]:
            if not name.upper().endswith(".IFO"):
                continue
            p = os.path.join(folder, name)
            size = os.path.getsize(p)
            with open(p, "rb") as f:
                head = f.read(SECTOR)
            first = name.upper() == "VIDEO_TS.IFO"
            if len(head) < SECTOR or head[:12] != (b"DVDVIDEO-VMG" if first else b"DVDVIDEO-VTS"):
                raise DiscError("damaged")
            sectors = size // SECTOR
            last = struct.unpack(">I", head[0x1C:0x20])[0]
            tables = struct.unpack(">8I", head[0xC4:0xE4] if first else head[0xC8:0xE8])
            if size % SECTOR or last >= sectors or any(t >= sectors for t in tables):
                raise DiscError("damaged")
    except OSError as e:
        raise DiscError("unreadable") from e


def _bd_indexes(folder: str) -> None:
    try:
        for sub, end, magic, count in (("PLAYLIST", ".MPLS", b"MPLS", 3), ("CLIPINF", ".CLPI", b"HDMV", 5)):
            for name in sorted(os.listdir(os.path.join(folder, sub)))[:2000]:
                if not name.upper().endswith(end):
                    continue
                p = os.path.join(folder, sub, name)
                size = os.path.getsize(p)
                with open(p, "rb") as f:
                    head = f.read(8 + 4 * count)
                if len(head) < 8 + 4 * count or head[:4] != magic or any(a >= size for a in struct.unpack(f">{count}I", head[8:])):
                    raise DiscError("damaged")
    except OSError as e:
        raise DiscError("unreadable") from e


def _command(disc: Disc) -> list[str]:
    start = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, str(Path(__file__).resolve().parent.parent / "run.pyw")]
    return [*start, "--disc-check", disc.kind, disc.device]


def check(disc: Disc) -> bool:
    """Whether the disc can be opened, played and searched without anything breaking. Takes a second or two."""
    try:
        return subprocess.run(_command(disc), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90,
                              creationflags=subprocess.CREATE_NO_WINDOW).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def check_main(kind: str, device: str) -> int:
    """The process of its own (run.pyw --disc-check)."""
    import locale

    from . import paths
    ctypes.windll.kernel32.SetErrorMode(0x8003)  # when it crashes, quietly
    paths.setup_dll_search_path()
    locale.setlocale(locale.LC_NUMERIC, "C")
    import mpv
    m = mpv.MPV(vo="null", ao="null", idle="yes", keep_open="yes", ytdl="no", hwdec="no", osc="no", input_default_bindings="no",
                vd_lavc_threads="2")
    failed = []

    @m.event_callback("end-file")
    def ended(e):
        if e.data.reason == mpv.MpvEventEndFile.ERROR:
            failed.append(1)

    def until(ok, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not failed:
            if ok():
                return True
            time.sleep(0.03)
        return False
    url, opts = sources.target(Disc(kind, device, "").name())
    m.loadfile(url, "replace", **opts)
    good = until(lambda: (m.time_pos or 0) > 0.1, 45)
    if good and (m.duration or 0) > 10:
        for part in (0.5, 0.9, 0.1):
            try:
                m.seek(m.duration * part, "absolute")
            except Exception:
                pass
            time.sleep(0.25)
        until(lambda: not m.seeking, 10)
    m._get_property("edition-list") if good else None
    m.terminate()  # what was broken quietly shows here
    return 0 if good else 3


def maybe(path: str) -> bool:
    """Whether it's worth looking for a disc here, told without waiting for a drive."""
    if is_image(path):
        return True
    root = os.path.abspath(path)
    drive, rest = os.path.splitdrive(root)
    if rest in ("", "\\") and ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 5:
        return True
    return os.path.isdir(root) and is_folder(root)


def is_folder(path: str) -> bool:
    """Whether a folder is a disc, without looking into it any further."""
    root = os.path.dirname(os.path.abspath(path)) if os.path.basename(path).upper() in ("VIDEO_TS", "BDMV") else path
    return os.path.isfile(os.path.join(root, "VIDEO_TS", "VIDEO_TS.IFO")) or os.path.isdir(os.path.join(root, "BDMV", "PLAYLIST"))


def scrambled(sector: bytes) -> bool:
    """Whether this piece of a DVD is encrypted: the discs say so in the open."""
    if len(sector) < 24 or sector[:4] != b"\0\0\1\xba":
        return False
    at = 14 + (sector[13] & 7)
    if sector[at:at + 3] != b"\0\0\1":
        return False
    kind = sector[at + 3]
    return (kind == 0xBD or 0xC0 <= kind <= 0xEF) and bool(sector[at + 6] & 0x30)


def _sample(f, start: int, size: int, places: int) -> bool:
    """Whether encrypted pieces turn up at places spread over `size` bytes from `start`."""
    count = size // SECTOR
    for k in range(places):
        first = min(count * k // places, max(0, count - 8))
        f.seek(start + first * SECTOR)
        data = f.read(8 * SECTOR)
        if any(scrambled(data[i:i + SECTOR]) for i in range(0, len(data) - SECTOR + 1, SECTOR)):
            return True
    return False


def _dvd_protected(folder: str, places: int) -> bool:
    try:
        vobs = [f for f in os.listdir(folder) if f.upper().endswith(".VOB") and not f.upper().endswith("_0.VOB")
                and f.upper() != "VIDEO_TS.VOB"]
        for name in sorted(vobs)[:60]:
            p = os.path.join(folder, name)
            with open(p, "rb") as f:
                if _sample(f, 0, os.path.getsize(p), places):
                    return True
    except OSError as e:
        raise DiscError("unreadable") from e  # a drive doesn't hand out encrypted pieces without being asked the right way
    return False


# ------------------------------------------------------------------------------------------- image files
def _iso_dir(f, lba: int, size: int) -> list[tuple[str, int, int, bool]]:
    f.seek(lba * SECTOR)
    data = f.read(min(size, 1 << 20))
    out, at = [], 0
    while at < len(data) and len(out) < 2000:
        n = data[at]
        if n == 0:
            at = (at // SECTOR + 1) * SECTOR  # entries don't cross sectors
            continue
        rec = data[at:at + n]
        if n < 34 or len(rec) < n or 33 + rec[32] > n:
            break
        name = rec[33:33 + rec[32]].split(b";")[0].decode("latin-1").upper()
        out.append((name, struct.unpack("<I", rec[2:6])[0], struct.unpack("<I", rec[10:14])[0], bool(rec[25] & 2)))
        at += n
    return out


def _look_image(path: str) -> Disc | None:
    label = os.path.splitext(os.path.basename(path))[0]
    try:
        total = os.path.getsize(path)
        with open(path, "rb") as f:
            f.seek(16 * SECTOR)
            head = f.read(SECTOR)
            names: dict[str, tuple[int, int]] = {}
            if head[1:6] == b"CD001" and len(head) == SECTOR:
                root = head[156:190]
                entries = _iso_dir(f, struct.unpack("<I", root[2:6])[0], struct.unpack("<I", root[10:14])[0])
                names = {n: (lba, size) for n, lba, size, folder in entries if folder}
            f.seek(0)
            start = f.read(24 << 20)  # the names in a UDF image are near its beginning
            has = lambda n: n in names or n.encode("ascii") in start or n.encode("utf-16-be") in start  # noqa: E731
            if has("VIDEO_TS"):
                vobs = [(lba, size) for n, lba, size, folder in _iso_dir(f, *names["VIDEO_TS"]) if not folder
                        and n.endswith(".VOB") and not n.endswith("_0.VOB") and n != "VIDEO_TS.VOB"] if "VIDEO_TS" in names else []
                parts = [(lba * SECTOR, size) for lba, size in vobs[:60] if lba * SECTOR + size <= total] or [(0, total)]
                places = max(12, 200 // len(parts))
                if any(_sample(f, at, size, places) for at, size in parts):
                    raise DiscError("protected")
                return Disc("dvd", os.path.abspath(path), label)
            if has("BDMV"):
                if has("AACS") and (b"Unit_Key" in start or "Unit_Key".encode("utf-16-be") in start or "AACS" in names):
                    raise DiscError("protected")
                return Disc("bd", os.path.abspath(path), label)
    except OSError as e:
        raise DiscError("unreadable") from e
    return None


MESSAGES = {
    "protected": "This disc is copy-protected. EG Player plays only discs without copy protection.",
    "unreadable": "This disc can't be read. It may be damaged, or copy-protected.",
    "damaged": "This disc is damaged, so EG Player doesn't open it.",
    "none": "There's no video disc here.",
}
