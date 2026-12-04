"""Settings in a file, to keep or to take to another PC. A file may have been changed by someone, or be damaged, so only known
settings with sensible values are taken from it, and nothing that decides where the player gets its updates, where it
writes files, or which other computers it talks to."""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field

from . import access, enhance, equalizer, saver, sources
from .positions import KEEP, Position, Positions, norm

KIND = "Lyrelight settings"
KINDS = (KIND, "EG Player settings")  # its first name
MOST_BYTES = 24 << 20

_ENHANCE = {"night": ("off", "light", "strong"), "voices": ("off", "on", "more"), "preset": (*enhance.PRESETS, "custom"),
            "deband": ("off", "light", "strong"), "fit": ("whole", "bars", "fill"), "hdr": ("auto", "bright", "detail"),
            "motion": ("off", "match", "smooth"), "skip_intro": ("off", "button", "auto"), "skip_credits": ("off", "button", "auto")}
_ACCESS = {"size": ("auto", "100", "115", "130", "150", "175", "200"), "contrast": ("auto", "off", "on"), "motion": ("auto", "off", "on"),
           "colour": ("off", "deutan", "protan", "tritan", "grey"), "loud": ("off", "soft", "softer"), "skip": (5, 10, 15, 30),
           "hide": ("normal", "5", "10", "always"), "patience": ("normal", "long", "wait"),
           "sub_style": ("outline", "shadow", "box", "none")}
# what else is kept: its type, and the values it may have (None: any of its type; two numbers: from, to)
_PLAIN: dict[str, tuple[type, tuple | None]] = {
    "autoplay": (bool, None), "resume": (bool, None), "click_to_pause": (bool, None), "show_frames": (bool, None),
    "movie/always": (bool, None), "captions/auto": (bool, None), "captions/beside": (bool, None), "captions/translate": (bool, None),
    "library/whole_pc": (bool, None), "library/programs": (bool, None), "update/auto": (bool, None),
    "volume": (float, (0.0, 200.0)), "browser/size": (int, (150, 420)),
    "browser/sort": (str, ("newest", "name", "largest", "longest", "oldest")), "fullscreen/kind": (str, ("borderless", "exclusive")),
    "hwdec": (str, ("auto-safe", "auto-copy-safe", "no")), "quality": (str, ("high", "balanced", "fast")),
    "view/on_top": (str, ("off", "playing", "always")), "window/windows_title_bar": (bool, None), "view/theme": (str, ("dark", "graphite", "midnight", "light", "system")),
    "taskbar/buttons": (bool, None), "taskbar/progress": (bool, None), "taskbar/jump": (bool, None), "taskbar/count": (int, (1, 15)),
    "eq/on": (bool, None), "eq/headroom": (bool, None),
    "saver/on": (bool, None), "saver/paused": (bool, None), "saver/wait": (float, saver.WAITS),
    "saver/fill": (bool, None), "saver/intro": (str, saver.INTROS),
    "music/volume": (float, (0.0, 1.0)), "music/level": (str, ("off", "auto", "song", "album")), "music/preamp": (float, (-12.0, 12.0)),
    "music/balance": (float, (-1.0, 1.0)), "music/mono": (int, (0, 1, 2)), "music/crossfeed": (float, (0.0, 1.0)),
    "music/crossfade": (float, (0.0, 12.0)), "music/repeat": (str, ("off", "all", "one")), "music/shuffle": (bool, None),
    "music/look": (int, (0, 1, 2)), "music/now": (int, (-1, 0, 1, 2)), "music/cover": (int, (90, 300)),
    "music/fx_on": (bool, None), "music/fx_match": (bool, None), "music/map": (str, ("genre", "folder")), "music/whole_pc": (bool, None), "music/leave": (bool, None),
    "music/order": (str, ("added", "title", "artist", "year", "played", "random")),
    "music/zip_what": (str, ("heard", "as_is")),
}
_LISTS = ("library/folders", "recent")
PLACES = ("library/", "music/folders", "music/whole_pc", "music/leave")    # where the media browser and the Music tab look
_NOT = ("enhance/device",)  # this PC's loudspeakers


class BackupError(ValueError):
    pass


@dataclass
class Backup:
    settings: dict[str, object] = field(default_factory=dict)
    positions: list[list] = field(default_factory=list)
    lists: dict[str, list[str]] = field(default_factory=dict)
    queue: list[str] = field(default_factory=list)
    left_out: int = 0
    made: str = ""


# ------------------------------------------------------------------------------------------- what's allowed
def _as(value, kind: type):
    """The value as this type, or None. QSettings gives back text for nearly everything."""
    try:
        if kind is bool:
            return value if isinstance(value, bool) else {"true": True, "false": False}.get(str(value).lower())
        if isinstance(value, (bool, list, dict)) or value is None:
            return None
        if kind is int:
            return int(float(value))
        if kind is float:
            x = float(value)
            return x if abs(x) < 1e12 else None
        return value if isinstance(value, str) and len(value) < 4000 and value.isprintable() else None
    except (ValueError, OverflowError):
        return None


def _fits(value, allowed) -> bool:
    if allowed is None:
        return True
    if len(allowed) == 2 and all(isinstance(a, (int, float)) and not isinstance(a, bool) for a in allowed):
        return allowed[0] <= value <= allowed[1]
    return value in allowed


def _path_list(value, network: bool) -> tuple[list[str], int]:
    """Paths and links that may be in a list, and how many were left out."""
    out, left = [], 0
    for p in value if isinstance(value, list) else [value]:
        good = isinstance(p, str) and 0 < len(p) < 4000 and p.isprintable()
        if good and "://" in p:
            good = sources.clean_link(p) == p
        elif good and not p.startswith("disc:"):
            good = bool(re.match(r"^([A-Za-z]:[\\/]|\\\\[^\\?.])", p))
        if good and not network and not sources.is_link(p) and p.lstrip("/").startswith("\\\\"):
            good = False
        if good:
            out.append(p)
        else:
            left += 1
    return out[:5000], left + max(0, len(out) - 5000)


def clean_setting(key: str, value) -> object | None:
    """The value as it may be stored, or None."""
    if key in _NOT:
        return None
    for prefix, defaults, choices in (("enhance/", enhance.DEFAULTS, _ENHANCE), ("access/", access.DEFAULTS, _ACCESS)):
        if key.startswith(prefix):
            name = key[len(prefix):]
            if name not in defaults:
                return None
            v = _as(value, type(defaults[name]))
            if v is None:
                return None
            if name in choices:
                return v if v in choices[name] else None
            if isinstance(v, bool):
                return v
            if isinstance(v, int):
                return v if -100 <= v <= 300 else None
            if name in ("sub_color", "sub_back"):
                return v if re.match(r"^#[0-9A-Fa-f]{6}$", v) else None
            return v if re.match(r"^[\w .+-]{0,60}$", v) else None  # a font's name
    if key in _PLAIN:
        kind, allowed = _PLAIN[key]
        v = _as(value, kind)
        return v if v is not None and _fits(v, allowed) else None
    if key == "captions/model" or key == "export/preset":
        v = _as(value, str)
        return v if v is not None and re.match(r"^[\w .+()-]{1,80}$", v) else None
    if key == "eq/bands":
        bands = equalizer.Equalizer._read(value if isinstance(value, str) else json.dumps(value))
        return json.dumps(bands) if bands else None
    if key in ("music/fx", "music/fx_sets", "music/fx_fav"):
        from .music import enhance as musicfx
        if key == "music/fx_fav":
            good = [k for k in str(value).split(",") if k in musicfx.BY_KEY]
            return ",".join(good) or None
        one = lambda items: [{k: v for k, v in x.data().items() if k != "file"} for x in musicfx.read_list(items)]  # without files: they're opened
        if key == "music/fx":
            return json.dumps(one(value), ensure_ascii=False) if one(value) else None
        try:
            sets = json.loads(value) if isinstance(value, str) else value
            good = {str(n)[:60]: one(i) for n, i in list(sets.items())[:60] if str(n).isprintable() and one(i)}
        except (ValueError, TypeError, AttributeError, RecursionError):
            return None
        return json.dumps(good, ensure_ascii=False) if good else None
    if key == "music/folders":  # read as soon as they're set: not on other computers, which would be told who's asking
        try:
            found = json.loads(value) if isinstance(value, str) else value
        except (ValueError, RecursionError):
            return None
        good = [p for p in _path_list(found, False)[0] if sources.is_file(p)] if isinstance(found, list) else []
        return json.dumps(good[:200], ensure_ascii=False) if good else None
    if key == "eq/own":
        try:
            own = json.loads(value) if isinstance(value, str) else value
            good = {str(n)[:40]: list(b) for n, x in own.items() if (b := equalizer._clean(x)) and str(n).isprintable()}
        except (ValueError, TypeError, AttributeError, RecursionError):
            return None
        return json.dumps(dict(list(good.items())[:100]), ensure_ascii=False)
    return None


# ------------------------------------------------------------------------------------------- writing
def collect(qs, positions: Positions, lists, queue: list[str]) -> dict:
    settings = {}
    for key in qs.allKeys():
        if key in _LISTS:
            settings[key] = _path_list(qs.value(key, []) or [], True)[0]
        elif (v := clean_setting(key, qs.value(key))) is not None:
            settings[key] = v
    return {"kind": KIND, "version": 1, "made": time.strftime("%Y-%m-%d %H:%M"), "settings": settings,
            "positions": [[positions.paths[k], p.pos, p.duration, round(p.when, 1), p.done] for k, p in positions.items.items()],
            "lists": lists.data(), "queue": list(queue)}


def write(path: str, data: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", errors="surrogatepass") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


# ------------------------------------------------------------------------------------------- reading
def read(path: str) -> Backup:
    try:
        with open(path, "rb") as f:
            raw = f.read(MOST_BYTES + 1)
    except OSError as e:
        raise BackupError(f"The file can't be read: {e.strerror or e}") from e
    if len(raw) > MOST_BYTES:
        raise BackupError("The file is too large to be a settings file.")
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, RecursionError) as e:
        raise BackupError("This isn't a settings file of Lyrelight, or it's damaged.") from e
    if not isinstance(data, dict) or data.get("kind") not in KINDS:
        raise BackupError("This isn't a settings file of Lyrelight.")
    if data.get("version") != 1:
        raise BackupError("This file was made by a newer Lyrelight.")
    out = Backup(made=str(data.get("made", ""))[:20])
    for key, value in (data.get("settings") or {}).items() if isinstance(data.get("settings"), dict) else ():
        if key in _LISTS:
            # folders are read as soon as they're set: not on other computers, which would be told who's asking
            good, left = _path_list(value, key != "library/folders")
            out.left_out += left
            if key == "library/folders":
                out.left_out += sum(not sources.is_file(p) for p in good)
                good = [p for p in good if sources.is_file(p)]
            out.settings[key] = good[:200]
            continue
        v = clean_setting(key, value) if isinstance(key, str) else None
        if v is None:
            out.left_out += 1
        else:
            out.settings[key] = v
    now = time.time()
    for row in data.get("positions") if isinstance(data.get("positions"), list) else ():
        try:
            p, pos, dur, when, done = row
            pos, dur, when = float(pos), float(dur), min(float(when), now)
            if _path_list(p, True)[0] != [p] or not (0 <= pos <= dur <= 1e8 or (pos == 0 and done)) or not when >= 0:
                raise ValueError
            out.positions.append([p, pos, dur, when, bool(done)])
        except (ValueError, TypeError):
            out.left_out += 1
        if len(out.positions) >= KEEP:
            break
    found = data.get("lists") if isinstance(data.get("lists"), dict) else {}
    for kind in ("favourites", "later"):
        good, left = _path_list(found.get(kind) or [], True)
        out.lists[kind] = good
        out.left_out += left
    out.queue, left = _path_list(data.get("queue") or [], True)
    out.left_out += left
    return out


def apply(b: Backup, qs, positions: Positions, lists, queue, what: set[str]) -> None:
    """what: "settings", "folders", "positions", "lists", "queue". Places and lists are added to what's there."""
    for key, value in b.settings.items():
        if ("folders" if key.startswith(PLACES) else "settings") in what:
            if key == "recent":
                have = qs.value("recent", []) or []
                have = [have] if isinstance(have, str) else list(have)
                value = list(dict.fromkeys(have + value))[:15]
            qs.setValue(key, value)
    if "settings" in what:
        for key in qs.allKeys():  # what the file doesn't mention is as it comes
            if key.startswith(("enhance/", "access/", "eq/")) and key not in b.settings and key not in _NOT:
                qs.remove(key)
    if "positions" in what:
        for p, pos, dur, when, done in b.positions:
            key = norm(p)
            old = positions.items.get(key)
            if old is None or old.when < when:
                positions.items[key], positions.paths[key] = Position(pos, dur, when, done), p
                positions._dirty = True
        positions.save()
    if "lists" in what:
        for kind, files in b.lists.items():
            lists.set(kind, files, True)
        lists.save()
    if "queue" in what:
        queue.add(b.queue)
    qs.sync()
