"""Lyrics: from the file itself, or an .lrc or .txt file beside it, or a draft made by listening on this PC (listen.py) or timed by
tapping (tapping.py), kept in Lyrelight's own folder and never written into the song. No Qt in here."""
from __future__ import annotations

import hashlib
import json
import os
import re
from bisect import bisect_right
from dataclasses import dataclass, field

from .. import paths
from . import tags

_STAMP = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
_WORD = re.compile(r"<(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?>")
_META = re.compile(r"^\[(ti|ar|al|au|by|re|ve|length|offset|la|#|id|tool)\s*:(.*)\]\s*$", re.I)
MOST = 1 << 20


@dataclass
class Line:
    at: float
    text: str
    words: list[tuple[float, str]] = field(default_factory=list)  # each with when it begins
    tr: str = ""        # the translation line under it, if there's one


@dataclass
class Lyrics:
    lines: list[Line] = field(default_factory=list)
    timed: bool = False
    source: str = ""
    draft: str = ""     # made by listening: "written" (heard from nothing) or "timed" (lyrics there were, timed); "" if not
    language: str = ""  # what was heard, where it was listened to
    translated: bool = False   # lines have a translation line

    def __bool__(self):
        return bool(self.lines)

    def index(self, t: float) -> int:
        """The line that's sung, -1 before the first."""
        return bisect_right([x.at for x in self.lines], t + 0.05) - 1 if self.timed else -1


def _sec(m) -> float:
    frac = m.group(3) or ""
    return int(m.group(1)) * 60 + int(m.group(2)) + (int(frac) / 10 ** len(frac) if frac else 0.0)


def parse(text: str, source: str = "") -> Lyrics:
    text = text[:MOST].replace("\r\n", "\n").replace("\r", "\n")
    offset = 0.0
    timed: list[Line] = []
    plain: list[str] = []
    for raw in text.split("\n")[:8000]:
        line = raw.strip().lstrip("﻿")
        m = _META.match(line)
        if m:
            if m.group(1).lower() == "offset":
                try:
                    offset = max(-60.0, min(60.0, float(m.group(2)) / 1000))
                except ValueError:
                    pass
            continue
        stamps = []
        while True:
            m = _STAMP.match(line)
            if not m or len(stamps) > 60:
                break
            stamps.append(_sec(m))
            line = line[m.end():].lstrip()
        if not stamps:
            plain.append(line)
            continue
        words: list[tuple[float, str]] = []
        marks = list(_WORD.finditer(line))
        if marks:
            for a, b in zip(marks, marks[1:] + [None]):
                w = line[a.end():b.start() if b else len(line)]
                if w.strip():
                    words.append((_sec(a), w))
            if line[:marks[0].start()].strip():
                words.insert(0, (stamps[0], line[:marks[0].start()]))
            line = _WORD.sub("", line)
        for s in stamps:
            d = s - stamps[0]
            timed.append(Line(s, " ".join(line.split()), [(t + d, w) for t, w in words]))
    if timed:
        timed.sort(key=lambda x: x.at)
        for x in timed:
            x.at = max(0.0, x.at - offset)
            x.words = [(max(0.0, t - offset), w) for t, w in x.words]
        while timed and not timed[-1].text and len(timed) > 1 and not timed[-2].text:
            timed.pop()
        return Lyrics(timed, True, source)
    while plain and not plain[0]:
        plain.pop(0)
    while plain and not plain[-1]:
        plain.pop()
    return Lyrics([Line(0.0, p[:2000]) for p in plain], False, source) if any(plain) else Lyrics()


# ------------------------------------------------------------------------------------------- drafts, by listening
DRAFT_VERSION = 1


def draft_file(path: str, sub: int = 0) -> str:
    """Where the draft of a song is kept: by where the song is (not what's in it, so retagging it doesn't lose it)"""
    key = hashlib.sha1(f"{os.path.normcase(os.path.abspath(path))}|{sub}".encode("utf-8", "replace")).hexdigest()[:24]
    return str(paths.data_dir() / "lyrics" / f"{key}.json")


def load_draft(path: str, sub: int = 0) -> dict | None:
    """What listening made of a song: {"lines": [...], "made": "written"/"timed", "language", "model", "translation": [[t0, t1,
    text], ...], "length"}; None if nothing"""
    try:
        with open(draft_file(path, sub), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or d.get("version") != DRAFT_VERSION or d.get("song") != os.path.abspath(path):
        return None
    return d


def save_draft(path: str, sub: int, **info) -> None:
    """Keeps what listening made (lines as Line, translation as (t0, t1, text)), with what was there before where not given"""
    d = load_draft(path, sub) or {}
    d.update({k: v for k, v in info.items() if k not in ("lines", "translation")})
    if "lines" in info:
        d["lines"] = [{"at": round(x.at, 3), "text": x.text, "words": [[round(t, 3), w] for t, w in x.words]} for x in info["lines"]]
    if "translation" in info:
        d["translation"] = [[round(a, 3), round(b, 3), t] for a, b, t in info["translation"]]
    _write(path, sub, d)


def _write(path: str, sub: int, d: dict) -> None:
    d["version"], d["song"], d["sub"] = DRAFT_VERSION, os.path.abspath(path), sub
    f = draft_file(path, sub)
    os.makedirs(os.path.dirname(f), exist_ok=True)
    tmp = f + ".tmp"
    with open(tmp, "w", encoding="utf-8") as out:
        json.dump(d, out, ensure_ascii=False)
    os.replace(tmp, f)


def remove_draft(path: str, sub: int = 0, what: str = "all") -> None:
    """what: "all", "lines" (the lyrics made, keeping a translation) or "translation" (the other way round)"""
    d = load_draft(path, sub)
    if d is None:
        return
    if what != "all":
        d.pop(what, None)
    if what == "all" or not d.get("lines") and not d.get("translation"):
        try:
            os.remove(draft_file(path, sub))
        except OSError:
            pass
    else:
        _write(path, sub, d)


def _lines(d: dict) -> list[Line]:
    out = []
    for x in d.get("lines") or []:
        try:
            out.append(Line(float(x["at"]), str(x["text"]), [(float(t), str(w)) for t, w in x.get("words") or []]))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def translate_lines(ly: Lyrics, segments: list) -> None:
    """Each line's translation: what was said, translated, while it's sung (the segments heard over most of its time)"""
    if not ly.timed or not segments:
        return
    lines = ly.lines
    ends = [x.at for x in lines[1:]] + [float("inf")]
    got: list[list[str]] = [[] for _ in lines]
    for seg in segments:
        try:
            a, b, text = float(seg[0]), float(seg[1]), str(seg[2]).strip()
        except (TypeError, ValueError, IndexError):
            continue
        if not text:
            continue
        best, most = -1, 0.0
        for i, x in enumerate(lines):
            if not x.text:
                continue
            o = min(b, ends[i] if ends[i] != float("inf") else b) - max(a, x.at)
            if o > most:
                best, most = i, o
        if best < 0:  # between lines: the nearest one that begins after it
            best = next((i for i, x in enumerate(lines) if x.text and x.at >= a), -1)
        if best >= 0:
            got[best].append(text)
    for x, g in zip(lines, got):
        x.tr = " ".join(" ".join(g).split())
    ly.translated = any(x.tr for x in lines)


def draft_lyrics(d: dict | None) -> Lyrics:
    if not d:
        return Lyrics()
    lines = _lines(d)
    if not lines:
        return Lyrics()
    made = d.get("made") if d.get("made") in ("timed", "tapped") else "written"
    return Lyrics(lines, True, "timed by you" if made == "tapped" else "listening on this PC", made, str(d.get("language") or ""))


def to_lrc(ly: Lyrics) -> str:
    """Timed lyrics as an .lrc file, a line each (for other players too); a line whose words are timed gets each word's time as
    well, in the enhanced form (<mm:ss.xx> before each word) that players showing words read, and the others pass over"""
    def stamp(t, a="[", b="]"):
        cs = int(round(max(0.0, t) * 100))
        return f"{a}{cs // 6000:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}{b}"

    def line(x):
        if x.words and " ".join(w.strip() for _, w in x.words if w.strip()) == x.text:
            return stamp(x.at) + " ".join(stamp(t, "<", ">") + w.strip() for t, w in x.words if w.strip())
        return stamp(x.at) + x.text
    head = [f"[la:{ly.language}]"] if ly.language else []
    how = "timed by tapping" if ly.draft == "tapped" else "by listening"
    return "\n".join(head + [f"[re:Lyrelight, {how}]"] + [line(x) for x in ly.lines]) + "\n"


def find(path: str, sub: int = 0, title: str = "") -> Lyrics:
    """The lyrics of a song: timed ones first, wherever they are (a draft made by listening is timed, but comes after timed ones
    there were; lyrics the listener timed by tapping come before all); a translation line made by listening, where there's one"""
    got = _find(path, sub, title)
    d = load_draft(path, sub)
    if d is not None:
        if d.get("lines") and (not got.timed or d.get("made") == "tapped"):
            got = draft_lyrics(d)
        translate_lines(got, d.get("translation") or [])
    return got


def _find(path: str, sub: int = 0, title: str = "") -> Lyrics:
    stem = os.path.splitext(path)[0]
    names = [stem + ".lrc", stem + ".txt", path + ".lrc"]
    if sub:  # one file for many songs: only lyrics under the song's own name
        safe = re.sub(r'[\\/:*?"<>|]', "_", title)
        names = [os.path.join(os.path.dirname(path), safe + e) for e in (".lrc", ".txt")] if safe else []
    best = Lyrics()
    for n in names:
        try:
            if os.path.getsize(n) > MOST:
                continue
            with open(n, "rb") as f:
                got = parse(tags.decode(f.read()), os.path.basename(n))
        except (OSError, ValueError):
            continue
        if got.timed:
            return got
        best = best or got
    if not sub:
        got = parse(tags.read(path).lyrics, "the file's tags")
        if got.timed or not best:
            return got if got else best
    return best
